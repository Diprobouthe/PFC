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
