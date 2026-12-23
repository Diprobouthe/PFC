from datetime import timedelta
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billboard.models import BillboardEntry
from billboard.presence_query import current_presence
from courts.models import CourtComplex
from friendly_games.models import PlayerCodename
from pfc_core.qr_utils import generate_player_token
from . import business_presence as presence
from .integration import process_presence
from .models import BusinessLiveStatus, LedgerTransaction, Sponsor, SponsorAccess
from .partner_access import configure_access, SESSION_KEY
from .services import EconomyError
from .tests import make_players


class BusinessPresenceTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [PlayerCodename.objects.get_or_create(player=p)[0].codename
                                     for p in (self.a, self.b, self.c)]
        config = override_settings(COMMUNITY_ECONOMY_ENABLED=True,
            COMMUNITY_HISTORICAL_LAUNCH=False,
            COMMUNITY_PILOT_PLAYER_IDS=f"{self.a.pk},{self.b.pk}",
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=2)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens")
        config.enable()
        self.addCleanup(config.disable)
        self.shop = self.make_shop("Shop")
        self.other = self.make_shop("Other")
        self.access = self.shop.partner_access
        self.court = CourtComplex.objects.create(name="Court", latitude=37.99, longitude=23.73)

    def make_shop(self, name):
        shop = Sponsor.objects.create(name=name, public_address="Athens", latitude=37.99,
            longitude=23.73, discoverable=True, presence_enabled=True, timezone_name="Europe/Athens")
        configure_access(shop, pin="12345678")
        return shop

    def scan(self, player, access=None):
        access = access or self.access
        _, token = presence.preview(access, generate_player_token(player.pk))
        return token

    def checkin(self, player):
        with self.captureOnCommitCallbacks(execute=True):
            return presence.confirm(self.access, self.scan(player), 37.99, 23.73)

    def court_presence(self, code):
        event = BillboardEntry.objects.create(codename=code, action_type="AT_COURTS",
            court_complex=self.court, location_verification="normal_radius")
        process_presence(event.pk)

    def test_shared_daily_reward_both_orders(self):
        self.court_presence(self.ca)
        self.checkin(self.a)
        self.checkin(self.b)
        self.court_presence(self.cb)
        self.checkin(self.b)
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 2)
        self.assertEqual(current_presence().count(), 2)
        self.assertFalse(current_presence().filter(business=self.shop).exists())

    def test_privacy_and_departure(self):
        row = self.checkin(self.a)
        self.assertIsNone(row.court_complex_id)
        self.assertEqual(presence.public_context(self.shop)["names"], [])
        self.assertTrue(presence.public_context(self.shop, self.a)["own_current"])
        self.assertNotIn("total", presence.public_context(self.shop))
        self.assertFalse(presence.public_context(self.shop, self.b)["own_current"])
        presence.change_own_presence(self.shop, self.b, "named")
        self.assertEqual(presence.public_context(self.shop)["names"], [])
        presence.change_own_presence(self.shop, self.a, "named")
        self.assertEqual(presence.public_context(self.shop)["names"], [self.a.name])
        presence.change_own_presence(self.shop, self.a, "anonymous")
        self.assertEqual(presence.public_context(self.shop)["names"], [])
        presence.change_own_presence(self.shop, self.a, "leave")
        self.assertFalse(presence.public_context(self.shop, self.a)["own_current"])

    def test_replay_does_not_reopen_or_mint(self):
        token = self.scan(self.a)
        with self.captureOnCommitCallbacks(execute=True):
            row = presence.confirm(self.access, token, 37.99, 23.73)
        presence.change_own_presence(self.shop, self.a, "leave")
        with self.captureOnCommitCallbacks(execute=True):
            replay = presence.confirm(self.access, token, 37.99, 23.73)
        self.assertEqual(row.pk, replay.pk)
        self.assertFalse(replay.is_active)
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 1)

    def test_wrong_partner_far_location_forgery_and_revocation(self):
        token = self.scan(self.a)
        for access, value, lat, lon in [
            (self.other.partner_access, token, 37.99, 23.73),
            (self.access, token, 0, 0),
            (self.access, token, "nan", 23.73),
            (self.access, token+"forged", 37.99, 23.73),
        ]:
            with self.assertRaises(EconomyError):
                presence.confirm(access, value, lat, lon)
        configure_access(self.shop, pin="87654321")
        with self.assertRaises(EconomyError):
            presence.confirm(self.access, token, 37.99, 23.73)
        self.assertFalse(BillboardEntry.objects.filter(business=self.shop).exists())

    def test_pilot_flag_and_player_eligibility(self):
        self.assertFalse(Sponsor.objects.create(name="Default").presence_enabled)
        with self.assertRaises(EconomyError):
            self.scan(self.c)
        token = self.scan(self.a)
        Sponsor.objects.filter(pk=self.shop.pk).update(presence_enabled=False)
        with self.assertRaises(EconomyError):
            presence.confirm(self.access, token, 37.99, 23.73)
        with self.assertRaises(EconomyError):
            self.scan(self.a)

    def test_stats_and_expiration(self):
        row = self.checkin(self.a)
        self.checkin(self.a)
        self.checkin(self.b)
        today = presence.aggregate_stats(self.shop)[0]
        self.assertEqual((today["visits"], today["unique_visitors"]), (3, 2))
        BillboardEntry.objects.filter(business=self.shop).update(created_at=timezone.now()-timedelta(hours=3))
        self.assertFalse(presence.public_context(self.shop, self.a)["own_current"])

    def test_staff_session_required_and_stats_owner_only(self):
        desk = reverse("community:partner_presence", args=[self.access.link_id])
        preview = reverse("community:partner_presence_preview", args=[self.access.link_id])
        self.assertEqual(self.client.get(desk).status_code, 302)
        self.assertEqual(self.client.post(preview, {"token": "invalid"}, content_type="application/json").status_code, 403)
        sess = self.client.session
        sess[SESSION_KEY] = {"link": str(self.access.link_id), "version": self.access.version,
                            "expires": timezone.now().timestamp()+3600}
        sess.save()
        response = self.client.get(desk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["stats"], [])
        response = self.client.post(preview, {"token": generate_player_token(self.a.pk)}, content_type="application/json")
        self.assertTrue(response.json()["ok"])

    def test_database_rejects_business_disguised_as_court(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            BillboardEntry.objects.create(codename=self.ca, action_type="AT_COURTS", business=self.shop,
                                          court_complex=self.court)


    def test_planning_is_private_and_never_awards_presence(self):
        plan = presence.plan_visit(self.shop, self.a, mode="plus30")
        process_presence(plan.pk)
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 0)
        self.assertFalse(presence.public_context(self.shop, self.a)["own_current"])
        self.assertTrue(presence.public_context(self.shop, self.a)["own_plan"])
        self.assertNotIn("going_total", presence.public_context(self.shop))
        self.assertEqual(presence.public_context(self.shop)["plans"], [])
        self.assertTrue(presence.public_context(self.shop, self.a)["own_plan"])
        self.assertEqual(presence.public_context(self.shop, self.b)["own_plan"], None)
        self.assertFalse(current_presence().filter(pk=plan.pk).exists())
        self.assertEqual(presence.aggregate_stats(self.shop)[0]["visits"], 0)

    def test_named_plan_replacement_cancel_and_qr_arrival(self):
        first = presence.plan_visit(self.shop, self.a, mode="plus30")
        replacement = presence.plan_visit(self.shop, self.a, mode="plus30", anonymous=False)
        first.refresh_from_db()
        self.assertEqual(first.going_status, "canceled")
        self.assertFalse(first.is_active)
        self.assertEqual(presence.public_context(self.shop)["plans"][0]["name"], self.a.name)
        presence.cancel_visit(self.shop, self.b)
        self.assertTrue(presence.public_context(self.shop, self.a)["own_plan"])
        self.assertNotIn("going_total", presence.public_context(self.shop))
        other = presence.plan_visit(self.other, self.a, mode="plus30")
        self.checkin(self.a)
        replacement.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(replacement.going_status, "arrived")
        self.assertFalse(replacement.is_active)
        self.assertTrue(other.is_active)
        self.assertIsNone(presence.public_context(self.shop, self.a)["own_plan"])
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 1)
        presence.cancel_visit(self.other, self.a)
        other.refresh_from_db()
        self.assertEqual(other.going_status, "canceled")

    def test_plan_expiration_and_disabled_business(self):
        plan = presence.plan_visit(self.shop, self.a, mode="plus30")
        BillboardEntry.objects.filter(pk=plan.pk).update(arrival_at=timezone.now()-timedelta(hours=3))
        self.assertIsNone(presence.public_context(self.shop, self.a)["own_plan"])
        with self.assertRaises(EconomyError):
            presence.plan_visit(self.shop, self.a, mode="manual", date_value="2000-01-01", time_value="12:00")
        self.shop.presence_enabled = False
        self.shop.save(update_fields=["presence_enabled"])
        with self.assertRaises(EconomyError):
            presence.plan_visit(self.shop, self.a, mode="plus30")
        self.assertEqual(self.client.get(reverse("community:business_presence_usage", args=[self.shop.pk])).status_code, 404)

    def test_private_usage_counts_distinct_verified_visitors_and_masks_small_groups(self):
        row = self.checkin(self.a)
        other = self.checkin(self.b)
        plan = presence.plan_visit(self.shop, self.c, mode="plus30")
        past = timezone.now()-timedelta(days=2)
        BillboardEntry.objects.filter(pk__in=[row.pk, other.pk, plan.pk]).update(created_at=past)
        usage = presence.public_usage(self.shop)
        self.assertIsNone(usage["total_30d"])
        self.assertTrue(all(entry["count"] is None for entry in usage["hourly"]))
        # A third verified historical visitor; a plan never counts as one.
        from uuid import uuid4
        third = BillboardEntry.objects.create(codename=self.cc, business=self.shop,
            action_type="AT_BUSINESS", business_checkin_id=uuid4(), business_checkin_access_version=1,
            presence_source="partner_checkin", location_verification="partner_attested")
        duplicate = self.checkin(self.a)
        BillboardEntry.objects.filter(pk__in=[third.pk, duplicate.pk]).update(created_at=past)
        self.assertEqual(self.client.get(reverse("community:business_presence_usage", args=[self.shop.pk])).status_code, 404)
        data = presence.public_usage(self.shop)
        self.assertEqual(data["total_7d"], 3)
        self.assertEqual(data["total_30d"], 3)
        self.assertEqual(max(item["count"] or 0 for item in data["hourly"]), 3)
        self.assertNotIn("codename", str(data))
        self.assertNotIn(self.a.name, str(data))

    def login_player(self, code):
        session = self.client.session
        session["player_codename"] = code
        session["session_active"] = True
        session.save()

    def gps(self, **extra):
        payload = {"presence_scope": "all", "latitude": 37.99, "longitude": 23.73,
                   "accuracy": 5, **extra}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("billboard:api_im_here"), payload,
                                    content_type="application/json")

    def test_home_same_position_typed_selection_and_shared_reward(self):
        # Deliberately overlapping typed targets, with potentially equal numeric IDs.
        self.login_player(self.ca)
        ambiguous = self.gps()
        self.assertEqual(ambiguous.status_code, 409)
        venues = ambiguous.json()["verification"]["venues"]
        self.assertEqual({v["venue_id"] for v in venues},
                         {f"court:{self.court.pk}", f"business:{self.shop.pk}", f"business:{self.other.pk}"})
        selected = self.gps(venue_id=f"business:{self.shop.pk}", confirm_ambiguous_venue=True)
        self.assertEqual(selected.status_code, 200, selected.content)
        row = BillboardEntry.objects.get(pk=selected.json()["entry_id"])
        self.assertEqual(row.business_id, self.shop.pk)
        self.assertIsNone(row.court_complex_id)
        self.assertEqual(row.location_verification, "user_confirmed_ambiguous")
        self.assertTrue(row.is_anonymous)
        self.assertFalse(current_presence().exists())
        self.assertTrue(presence.public_context(self.shop, self.a)["own_current"])
        self.assertNotIn("total", presence.public_context(self.shop))
        retry = self.gps(venue_id=f"business:{self.shop.pk}", confirm_ambiguous_venue=True)
        self.assertEqual(retry.json()["entry_id"], row.pk)
        court_response = self.gps(venue_id=f"court:{self.court.pk}", confirm_ambiguous_venue=True)
        self.assertTrue(court_response.json()["ok"], court_response.content)
        self.assertTrue(current_presence().filter(court_complex=self.court).exists())
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 1)
        # Reverse order, for a different player.
        self.login_player(self.cb)
        self.court_presence(self.cb)
        self.assertTrue(self.gps(venue_id=f"business:{self.shop.pk}", confirm_ambiguous_venue=True,
                                 business_show_name=True, codename=self.ca).json()["ok"])
        self.assertEqual(presence.public_context(self.shop)["names"], [self.b.name])
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 2)

    def test_gps_rejects_unconfirmed_wrong_disabled_and_ineligible(self):
        self.login_player(self.ca)
        for kwargs in [
            {"venue_id": "business:999999999", "confirm_ambiguous_venue": True},
            {"latitude": 0, "longitude": 0, "venue_id": f"business:{self.shop.pk}", "confirm_ambiguous_venue": True},
        ]:
            self.assertFalse(self.gps(**kwargs).json()["ok"])
        self.shop.presence_enabled = False
        self.shop.save(update_fields=["presence_enabled"])
        self.assertFalse(self.gps(venue_id=f"business:{self.shop.pk}", confirm_ambiguous_venue=True).json()["ok"])
        self.login_player(self.cc)
        self.assertEqual(self.gps(venue_id=f"business:{self.other.pk}",
                                  confirm_ambiguous_venue=True).status_code, 403)
        self.assertFalse(BillboardEntry.objects.filter(action_type="AT_BUSINESS").exists())

    def test_legacy_court_api_remains_court_only(self):
        self.login_player(self.ca)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("billboard:api_im_here"),
                {"latitude": 37.99, "longitude": 23.73}, content_type="application/json")
        self.assertTrue(response.json()["ok"], response.content)
        self.assertEqual(response.json()["court_id"], self.court.pk)
        self.assertFalse(BillboardEntry.objects.filter(business__isnull=False).exists())

    def test_coarse_lookup_includes_pilot_businesses_only(self):
        self.login_player(self.ca)
        self.other.presence_enabled = False
        self.other.save(update_fields=["presence_enabled"])
        private = self.make_shop("Private")
        private.discoverable = False
        private.save(update_fields=["discoverable"])
        response = self.client.post(reverse("home_presence_candidates"),
            {"latitude": 37.99, "longitude": 23.73}, content_type="application/json")
        self.assertEqual({v["venue_id"] for v in response.json()["venues"]},
                         {f"court:{self.court.pk}", f"business:{self.shop.pk}"})
        self.assertFalse(BillboardEntry.objects.exists())

    def test_advanced_owner_only_private_aggregates(self):
        from .partner_access import OWNER_SESSION_KEY
        self.access.owner_pin_hash = "configured"
        self.access.save(update_fields=["owner_pin_hash"])
        url = reverse("community:partner_presence", args=[self.access.link_id])
        session = self.client.session
        session[SESSION_KEY] = {"link": str(self.access.link_id), "version": self.access.version,
                                "expires": timezone.now().timestamp()+3600}
        session[OWNER_SESSION_KEY] = {"link": str(self.access.link_id), "version": self.access.owner_version,
                                      "expires": timezone.now().timestamp()+3600}
        session.save()
        self.checkin(self.a)
        analytics_url = reverse("community:partner_presence_usage", args=[self.access.link_id])
        self.assertEqual(self.client.get(analytics_url).status_code, 404)
        basic = self.client.get(url)
        self.assertTrue(basic.context["owner"])
        self.assertFalse(basic.context["advanced_owner"])
        self.assertIsNone(basic.context["advanced_stats"])
        self.shop.plan = Sponsor.Plan.ADVANCED
        self.shop.save(update_fields=["plan"])
        advanced = self.client.get(url)
        self.assertTrue(advanced.context["advanced_owner"])
        self.assertEqual(self.client.get(analytics_url).json()["current"], 1)
        self.assertEqual(self.client.get(reverse("community:partner_presence_usage", args=[self.other.partner_access.link_id])).status_code, 404)
        stats = advanced.context["advanced_stats"]
        self.assertEqual(stats["unique_visitors"], 1)
        self.assertEqual(stats["visits"], 1)
        self.assertNotIn(self.ca, str(stats))
        session = self.client.session
        session.pop(OWNER_SESSION_KEY)
        session.save()
        self.assertIsNone(self.client.get(url).context["advanced_stats"])
        self.assertEqual(self.client.get(analytics_url).status_code, 404)

    def test_unverified_manual_business_entry_is_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            BillboardEntry.objects.create(codename=self.ca, business=self.shop, action_type="AT_BUSINESS")

    def test_single_business_manual_gps_and_plan_completion(self):
        self.login_player(self.ca)
        self.court.operational_enabled = False
        self.court.save(update_fields=["operational_enabled"])
        self.other.presence_enabled = False
        self.other.save(update_fields=["presence_enabled"])
        plan = presence.plan_visit(self.shop, self.a, mode="plus30")
        response = self.gps()
        self.assertEqual(response.status_code, 200, response.content)
        row = BillboardEntry.objects.get(pk=response.json()["entry_id"])
        self.assertEqual(row.location_verification, "normal_radius")
        plan.refresh_from_db()
        self.assertEqual(plan.going_status, "arrived")
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 1)
        self.assertEqual(presence.public_context(self.shop)["names"], [])

    def test_identical_numeric_ids_do_not_choose_the_wrong_venue(self):
        shared_id = 900001
        court = CourtComplex.objects.create(pk=shared_id, name="Adjacent court",
                                           latitude=37.99, longitude=23.73)
        business = Sponsor.objects.create(pk=shared_id, name="Adjacent shop",
            public_address="Athens", latitude=37.99, longitude=23.73,
            discoverable=True, presence_enabled=True)
        self.login_player(self.ca)
        response = self.gps(venue_id=f"business:{shared_id}", confirm_ambiguous_venue=True)
        self.assertTrue(response.json()["ok"], response.content)
        self.assertTrue(BillboardEntry.objects.filter(business=business, court_complex__isnull=True).exists())
        self.assertFalse(BillboardEntry.objects.filter(court_complex=court).exists())

    def test_business_live_report_staff_scope_and_expiry(self):
        desk = reverse("community:partner", args=[self.access.link_id])
        public = reverse("community:business_detail", args=[self.shop.pk])
        data = {"action": "live_status", "activity": "lively"}
        self.assertEqual(self.client.post(desk, data).status_code, 403)
        self.assertFalse(BusinessLiveStatus.objects.exists())
        session = self.client.session
        session[SESSION_KEY] = {"link": str(self.access.link_id), "version": self.access.version,
                                "expires": timezone.now().timestamp()+3600}
        session.save()
        self.assertEqual(self.client.post(reverse("community:partner", args=[self.other.partner_access.link_id]), data).status_code, 403)
        self.assertEqual(self.client.post(desk, {"action": "live_status", "activity": "invalid"}).status_code, 400)
        for activity in BusinessLiveStatus.Activity.values:
            self.assertEqual(self.client.post(desk, {"action": "live_status", "activity": activity}).status_code, 302)
            self.assertEqual(BusinessLiveStatus.current_for(self.shop).activity, activity)
        self.assertEqual(BusinessLiveStatus.objects.count(), 1)
        profile = self.client.get(public)
        self.assertContains(profile, 'id="business-live-report"')
        self.assertContains(profile, 'class="business-live-bars full"')
        html = profile.content.decode()
        self.assertLess(html.index('id="business-live-report"'), html.index('class="business-address"'))
        self.assertNotContains(self.client.get(public), 'id="business-usage"')
        self.assertNotIn("total", self.client.get(public).context["live_presence"])
        self.assertEqual(self.client.get(reverse("community:business_presence_usage", args=[self.shop.pk])).status_code, 404)
        BusinessLiveStatus.objects.update(updated_at=timezone.now()-timedelta(minutes=30))
        self.assertIsNone(BusinessLiveStatus.current_for(self.shop))
        self.assertNotContains(self.client.get(public), 'id="business-live-report"')
        self.assertEqual(BusinessLiveStatus.objects.count(), 1)
        self.client.post(desk, data)
        self.client.post(desk, {"action": "live_status", "activity": ""})
        self.assertIsNone(BusinessLiveStatus.current_for(self.shop))
        self.assertFalse(BillboardEntry.objects.filter(business=self.shop).exists())
        self.assertFalse(LedgerTransaction.objects.filter(reason="presence").exists())
        configure_access(self.shop, pin="87654321")
        self.assertEqual(self.client.post(desk, data).status_code, 403)
