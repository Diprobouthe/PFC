"""Court allocation must never escape a tournament's explicit venue scope."""
from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from courts.models import Court, CourtComplex
from matches.lifecycle import (
    MatchLifecycleError,
    activate_verified_match,
    allocate_ready_matches,
    cancel_stale_match,
    promote_one_waiting_match,
)
from matches.models import Match
from teams.models import Team
from tournaments.models import Stage, Tournament
from tournaments.poule_models import Poule


class CourtScopeTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.tournament = Tournament.objects.create(
            name="Distributed", format="multi_stage", play_format="doublets",
            start_date=now, end_date=now + timedelta(days=1),
        )
        self.unconfigured = Tournament.objects.create(
            name="Unconfigured", play_format="doublets",
            start_date=now, end_date=now + timedelta(days=1),
        )
        self.stage = Stage.objects.create(
            tournament=self.tournament, stage_number=1, format="poule",
            num_qualifiers=2,
        )
        self.unrelated = Court.objects.create(number=70100)
        self.athens = Court.objects.create(number=70101)
        self.paris = Court.objects.create(number=70102)
        self.final = Court.objects.create(number=70103)
        for name, court, tz in (
            ("Unrelated", self.unrelated, "America/New_York"),
            ("Athens", self.athens, "Europe/Athens"),
            ("Paris", self.paris, "Europe/Paris"),
            ("Final", self.final, "Europe/Athens"),
        ):
            complex_obj = CourtComplex.objects.create(name=name, timezone_name=tz)
            complex_obj.courts.add(court)
        self.tournament.courts.add(self.athens, self.paris, self.final)
        self.a = Poule.objects.create(stage=self.stage, name="Athens")
        self.b = Poule.objects.create(stage=self.stage, name="Paris")
        self.empty = Poule.objects.create(stage=self.stage, name="Missing assignment")
        self.a.courts.add(self.athens)
        self.b.courts.add(self.paris)
        self.team1 = Team.objects.create(name="North", pin="701001")
        self.team2 = Team.objects.create(name="South", pin="701002")

    def match(self, poule=None, tournament=None, **kwargs):
        return Match.objects.create(
            tournament=tournament or self.tournament, poule=poule,
            team1=self.team1, team2=self.team2,
            status="pending_verification", **kwargs,
        )

    def assert_waiting(self, match):
        match.refresh_from_db()
        self.assertEqual(match.status, "pending_verification")
        self.assertTrue(match.waiting_for_court)
        self.assertIsNone(match.court_id)

    def test_single_claim_is_local_to_poule(self):
        a_match, b_match = self.match(self.a), self.match(self.b)
        self.assertEqual(activate_verified_match(a_match.pk).court_id, self.athens.pk)
        self.assertEqual(activate_verified_match(b_match.pk).court_id, self.paris.pk)
        self.assertTrue(Court.objects.get(pk=self.unrelated.pk).is_available)

    def test_unconfigured_and_empty_group_wait_instead_of_claiming_other_venue(self):
        for match in (self.match(self.empty), self.match(tournament=self.unconfigured)):
            self.assertEqual(activate_verified_match(match.pk).state, "waiting_for_court")
            self.assert_waiting(match)
        self.assertIsNone(promote_one_waiting_match())
        self.assertEqual(Court.objects.filter(is_available=True).count(), 4)

    def test_manual_claim_cannot_escape_scope(self):
        match = self.match(self.a)
        for court in (self.unrelated, self.paris, self.final):
            outcome = activate_verified_match(match.pk, requested_court_id=court.pk)
            self.assertEqual(outcome.state, "waiting_for_court")
        self.assert_waiting(match)
        self.assertEqual(
            activate_verified_match(match.pk, requested_court_id=self.athens.pk).court_id,
            self.athens.pk,
        )

    def test_invalid_preassignment_rejected_without_reservation(self):
        match = self.match(self.a, court=self.paris)
        with self.assertRaises(MatchLifecycleError):
            activate_verified_match(match.pk)
        self.assertTrue(Court.objects.get(pk=self.paris.pk).is_available)

    def test_batch_allocates_distributed_groups_and_waits_for_missing_pools(self):
        # Many unrelated Courts must not enter the allocation query or result.
        Court.objects.bulk_create([Court(number=71000+i) for i in range(1000)])
        a_match, b_match = self.match(self.a), self.match(self.b)
        empty = self.match(self.empty)
        unconfigured = self.match(tournament=self.unconfigured)
        main = self.match()
        with CaptureQueriesContext(connection) as queries:
            outcomes = allocate_ready_matches([m.pk for m in (
                a_match, b_match, empty, unconfigured, main
            )])
        self.assertEqual(
            {o.match_id: o.court_id for o in outcomes},
            {a_match.pk: self.athens.pk, b_match.pk: self.paris.pk,
             empty.pk: None, unconfigured.pk: None, main.pk: self.final.pk},
        )
        self.assert_waiting(empty)
        self.assert_waiting(unconfigured)
        court_selects = [q["sql"] for q in queries.captured_queries
                         if q["sql"].startswith("SELECT") and 'FROM "courts_court"' in q["sql"]]
        self.assertTrue(court_selects)
        self.assertTrue(all(' IN (' in sql for sql in court_selects), court_selects)
        self.assertEqual(Court.objects.filter(is_available=False).count(), 3)

    def test_release_skips_older_incompatible_match(self):
        current = self.match(self.b)
        activate_verified_match(current.pk)
        older = self.match(self.a, waiting_for_court=True)
        empty = self.match(self.empty, waiting_for_court=True)
        proper = self.match(self.b, waiting_for_court=True)
        cancel_stale_match(current.pk)
        self.assert_waiting(older)
        self.assert_waiting(empty)
        proper.refresh_from_db()
        self.assertEqual(proper.court_id, self.paris.pk)
        self.assertEqual(proper.status, "active")

    def test_preferred_promotion_does_not_claim_an_unrelated_court(self):
        match = self.match(self.a, waiting_for_court=True)
        self.assertIsNone(promote_one_waiting_match(preferred_court_id=self.paris.pk))
        self.assert_waiting(match)
        self.assertEqual(
            promote_one_waiting_match(preferred_court_id=self.athens.pk).match_id,
            match.pk,
        )

    def test_recovery_skips_unrelated_first_court_and_respects_exclusion(self):
        match = self.match(self.a, waiting_for_court=True)
        self.assertIsNone(promote_one_waiting_match(exclude_match_ids=[match.pk]))
        self.assertEqual(promote_one_waiting_match().court_id, self.athens.pk)
        self.assertTrue(Court.objects.get(pk=self.unrelated.pk).is_available)

    def test_non_group_uses_tournament_pool_for_recovery(self):
        match = self.match(waiting_for_court=True)
        self.assertEqual(promote_one_waiting_match().match_id, match.pk)
        match.refresh_from_db()
        self.assertEqual(match.court_id, self.athens.pk)

    def test_full_group_waits_while_other_locations_have_free_courts(self):
        current = self.match(self.a)
        activate_verified_match(current.pk)
        match = self.match(self.a)
        self.assertEqual(activate_verified_match(match.pk).state, "waiting_for_court")
        self.assert_waiting(match)
        self.assertIsNone(promote_one_waiting_match())
        self.assertTrue(Court.objects.get(pk=self.paris.pk).is_available)

    def test_staff_form_lists_only_group_courts_and_rejects_forged_post(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        staff = get_user_model().objects.create_user(username="court-staff", is_staff=True)
        self.client.force_login(staff)
        match = self.match(self.a)
        url = reverse("assign_court", args=[match.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["available_courts"]), [self.athens])
        self.assertContains(response, 'name="court_id"')
        response = self.client.post(url, {"court_id": self.paris.pk})
        self.assertEqual(response.status_code, 200)
        self.assert_waiting(match)
        response = self.client.post(url, {"court_id": self.athens.pk})
        self.assertEqual(response.status_code, 302)
        match.refresh_from_db()
        self.assertEqual(match.court_id, self.athens.pk)
