from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from django.test import TestCase
from django.urls import reverse
from courts.models import Court, CourtComplex
from simple_creator.models import TournamentScenario, VoucherCode, VenueVoucher
from tournaments.models import Tournament, TournamentCourt


class SimpleCreatorVenueTests(TestCase):
    def setUp(self):
        self.virtual = CourtComplex.objects.create(name="PFC Virtual Courts")
        self.physical = CourtComplex.objects.create(name="Real", latitude=37.9, longitude=23.7, timezone_name="Europe/London")
        self.other = CourtComplex.objects.create(name="Other", latitude=40, longitude=24)
        self.unknown = CourtComplex.objects.create(name="No GPS")
        for i, venue in enumerate((self.virtual, self.physical, self.other, self.unknown)):
            venue.courts.add(Court.objects.create(number=92000+i, is_available=True))
        self.scenario = TournamentScenario.objects.create(
            name="venue-test", display_name="Venue Test", description="test",
            default_court_complex=self.other, tournament_type="swiss", draft_type="snake",
            is_free=True, max_courts=2, recommended_courts=1)
        self.code = VenueVoucher.objects.create(code="VENUE-A", court_complex=self.physical)
        self.url = reverse("create_simple_tournament")
        self.data = {"scenario": self.scenario.name, "format": "doubles", "num_courts": "1"}

    def post(self, **kw):
        return self.client.post(self.url, {**self.data, **kw})

    def assert_rejected(self, **kw):
        before = Tournament.objects.count()
        self.assertEqual(self.post(**kw).url, reverse("simple_creator_home"))
        self.assertEqual(Tournament.objects.count(), before)
        self.code.refresh_from_db()
        self.assertFalse(self.code.is_used)

    def test_virtual_default_never_uses_scenario_venue(self):
        self.assertEqual(self.post().url, reverse("simple_creator_success"))
        t = Tournament.objects.latest("pk")
        self.assertEqual(TournamentCourt.objects.get(tournament=t).court_id, self.virtual.courts.get().pk)

    def test_physical_requires_matching_unused_code(self):
        self.assert_rejected(court_complex_id=self.physical.pk)
        self.assert_rejected(court_complex_id=self.other.pk, venue_voucher_code=self.code.code)
        self.assert_rejected(court_complex_id=self.unknown.pk, venue_voucher_code=self.code.code)
        self.assert_rejected(court_complex_id="bad")
        self.assertEqual(self.post(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code).url,
                         reverse("simple_creator_success"))
        self.code.refresh_from_db()
        self.assertTrue(self.code.is_used)
        self.assertEqual(TournamentCourt.objects.get(tournament=self.code.used_for_tournament).court_id,
                         self.physical.courts.get().pk)
        self.assertEqual(self.post(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code).url,
                         reverse("simple_creator_home"))

    def test_limits_and_atomic_failure(self):
        self.assert_rejected(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code, num_courts="2")
        self.assert_rejected(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code, num_courts="3")
        with patch("tournaments.models.TournamentCourt.objects.create", side_effect=ValueError("test rollback")):
            self.assert_rejected(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code)

    def test_paid_scenario_requires_both_codes_for_real_venue(self):
        self.scenario.is_free = False
        self.scenario.save(update_fields=["is_free"])
        scenario_code = VoucherCode.objects.create(code="SCENARIO-A", scenario=self.scenario)
        self.assert_rejected(court_complex_id=self.physical.pk, voucher_code=scenario_code.code)
        scenario_code.refresh_from_db()
        self.assertFalse(scenario_code.is_used)
        self.assert_rejected(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code)
        self.assertEqual(self.post(court_complex_id=self.physical.pk, voucher_code=scenario_code.code,
                                  venue_voucher_code=self.code.code).url, reverse("simple_creator_success"))
        scenario_code.refresh_from_db()
        self.code.refresh_from_db()
        self.assertTrue(scenario_code.is_used)
        self.assertTrue(self.code.is_used)
        self.assertEqual(scenario_code.used_for_tournament_id, self.code.used_for_tournament_id)

    @patch("pfc_core.simple_creator.timezone.now")
    def test_selected_physical_timezone_not_legacy_scenario_timezone(self, now):
        now.return_value = datetime(2026, 12, 14, 12, tzinfo=ZoneInfo("UTC"))
        response = self.post(court_complex_id=self.physical.pk, venue_voucher_code=self.code.code,
                             schedule_mode="scheduled", scheduled_start="2026-12-15T17:00")
        self.assertEqual(response.url, reverse("simple_creator_success"))
        self.code.refresh_from_db()
        self.assertEqual(self.code.used_for_tournament.start_date,
                         datetime(2026, 12, 15, 17, tzinfo=ZoneInfo("UTC")))

    def test_paid_scenario_at_virtual_requires_only_scenario_code(self):
        self.scenario.is_free = False
        self.scenario.save(update_fields=["is_free"])
        scenario_code = VoucherCode.objects.create(code="SCENARIO-B", scenario=self.scenario)
        self.assert_rejected(court_complex_id=self.virtual.pk)
        self.assertEqual(self.post(court_complex_id=self.virtual.pk, voucher_code=scenario_code.code).url,
                         reverse("simple_creator_success"))
        scenario_code.refresh_from_db()
        self.code.refresh_from_db()
        self.assertTrue(scenario_code.is_used)
        self.assertFalse(self.code.is_used)

    def test_home_excludes_non_geolocated_other_and_defaults_virtual(self):
        response = self.client.get(reverse("simple_creator_home"))
        self.assertContains(response, 'PFC Virtual Courts')
        self.assertNotContains(response, '>No GPS')
        self.assertEqual(response.context["venues"][0]["id"], self.virtual.pk)

    def test_search_is_bounded_and_preserves_eligibility(self):
        from simple_creator.venue_policy import VENUE_PAGE_SIZE
        self.physical.description = "Athens Greece"
        self.physical.save(update_fields=["description"])
        self.physical.courts.update(is_available=False)
        CourtComplex.objects.create(name="Empty Athens", latitude=37, longitude=23)
        invalid = CourtComplex.objects.create(name="Invalid Athens", latitude=91, longitude=23)
        invalid.courts.add(self.other.courts.get())
        extra = CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Athens {i:04d}", latitude=37, longitude=23)
            for i in range(250)
        ])
        through = CourtComplex.courts.through
        court_id = self.other.courts.get().pk
        through.objects.bulk_create([
            through(courtcomplex_id=v.pk, court_id=court_id)
            for v in extra
        ])
        home = self.client.get(reverse("simple_creator_home"))
        self.assertEqual([v["id"] for v in home.context["venues"]], [self.virtual.pk])
        self.assertNotContains(home, "Athens 0000")
        url = reverse("simple_creator_venue_search")
        first = self.client.get(url, {"q": "Athens"}).json()
        second = self.client.get(url, {"q": "Athens", "page": 2}).json()
        self.assertEqual(len(first["venues"]), VENUE_PAGE_SIZE)
        self.assertTrue(first["has_next"])
        self.assertTrue(second["has_previous"])
        self.assertFalse({v["id"] for v in first["venues"]} & {v["id"] for v in second["venues"]})
        result = self.client.get(url, {"q": "Greece"}).json()
        self.assertEqual(result["venues"], [{"id": self.physical.pk, "name": "Real",
                                            "is_virtual": False, "available_count": 0}])
        for term in ("Empty Athens", "Invalid Athens", "No GPS", "PFC Virtual Courts"):
            self.assertEqual(self.client.get(url, {"q": term}).json()["venues"], [])
        self.assertEqual(self.client.post(url).status_code, 405)

    def test_direct_resolution_and_ambiguous_virtual(self):
        from simple_creator.venue_policy import resolve_venue
        with self.assertNumQueries(1):
            self.assertEqual(resolve_venue(self.physical.pk).pk, self.physical.pk)
        self.assertIsNone(resolve_venue(str(2**80)))
        duplicate = CourtComplex.objects.create(name="PFC Virtual Courts")
        self.assertEqual(resolve_venue(None).pk, self.virtual.pk)
        duplicate.courts.add(self.other.courts.get())
        self.assertIsNone(resolve_venue(None))
        self.assertIsNone(resolve_venue(self.virtual.pk))
        self.assertEqual(self.client.get(reverse("simple_creator_home")).context["venues"], [])
        self.assertEqual(resolve_venue(self.physical.pk).pk, self.physical.pk)
