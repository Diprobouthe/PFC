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
from .models import LedgerTransaction, Sponsor, SponsorAccess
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
        self.assertEqual(presence.public_context(self.shop)["total"], 1)
        self.assertFalse(presence.public_context(self.shop, self.b)["own_current"])
        presence.change_own_presence(self.shop, self.b, "named")
        self.assertEqual(presence.public_context(self.shop)["names"], [])
        presence.change_own_presence(self.shop, self.a, "named")
        self.assertEqual(presence.public_context(self.shop)["names"], [self.a.name])
        presence.change_own_presence(self.shop, self.a, "anonymous")
        self.assertEqual(presence.public_context(self.shop)["names"], [])
        presence.change_own_presence(self.shop, self.a, "leave")
        self.assertEqual(presence.public_context(self.shop)["total"], 0)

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
        self.assertEqual(presence.public_context(self.shop)["total"], 0)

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
        self.assertEqual(presence.public_context(self.shop)["total"], 0)
        self.assertEqual(presence.public_context(self.shop)["going_total"], 1)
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
        self.assertEqual(presence.public_context(self.shop)["going_total"], 1)
        other = presence.plan_visit(self.other, self.a, mode="plus30")
        self.checkin(self.a)
        replacement.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(replacement.going_status, "arrived")
        self.assertFalse(replacement.is_active)
        self.assertTrue(other.is_active)
        self.assertEqual(presence.public_context(self.shop)["going_total"], 0)
        self.assertEqual(LedgerTransaction.objects.filter(reason="presence").count(), 1)
        presence.cancel_visit(self.other, self.a)
        other.refresh_from_db()
        self.assertEqual(other.going_status, "canceled")

    def test_plan_expiration_and_disabled_business(self):
        plan = presence.plan_visit(self.shop, self.a, mode="plus30")
        BillboardEntry.objects.filter(pk=plan.pk).update(arrival_at=timezone.now()-timedelta(hours=3))
        self.assertEqual(presence.public_context(self.shop)["going_total"], 0)
        with self.assertRaises(EconomyError):
            presence.plan_visit(self.shop, self.a, mode="manual", date_value="2000-01-01", time_value="12:00")
        self.shop.presence_enabled = False
        self.shop.save(update_fields=["presence_enabled"])
        with self.assertRaises(EconomyError):
            presence.plan_visit(self.shop, self.a, mode="plus30")
        self.assertEqual(self.client.get(reverse("community:business_presence_usage", args=[self.shop.pk])).status_code, 404)

    def test_public_usage_counts_distinct_verified_visitors_and_masks_small_groups(self):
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
        data = self.client.get(reverse("community:business_presence_usage", args=[self.shop.pk])).json()
        self.assertEqual(data["total_7d"], 3)
        self.assertEqual(data["total_30d"], 3)
        self.assertEqual(max(item["count"] or 0 for item in data["hourly"]), 3)
        self.assertNotIn("codename", str(data))
        self.assertNotIn(self.a.name, str(data))
