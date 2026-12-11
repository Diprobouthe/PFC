import json
import uuid

from django.test import Client, TestCase
from django.urls import reverse

from . import discount_redemption as qr, discount_rollout as rollout
from .discount_services import issue_pass
from .models import DiscountPass, DiscountQR, DiscountRollout, DiscountRolloutEvent, LedgerTransaction
from .services import EconomyError
from .test_discount_redemption import RedemptionFixture
from .test_market import MarketFixture
from .tests import award, balance


class DiscountRolloutDefaultTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()

    def test_default_disabled_and_manager_only(self):
        self.assertEqual(rollout.state().mode, "disabled")
        self.assertFalse(rollout.allowed(rollout.state(), player_id=self.a.pk))
        url = reverse("community:discount_rollout")
        self.assertEqual(self.client.get(url).status_code, 404)
        def login(client, code):
            session = client.session
            session["player_codename"] = code
            session.save()
        login(self.client, self.cb)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"mode": "live", "revision": 0, "confirm": "on"}).status_code, 404)
        login(self.client, self.ca)
        self.assertContains(self.client.get(url), "Disabled")
        self.assertContains(self.client.post(url, {"mode": "live", "revision": 0}), "required")
        strict = Client(enforce_csrf_checks=True)
        login(strict, self.ca)
        self.assertEqual(strict.post(url, {"mode": "live", "revision": 0, "confirm": "on"}).status_code, 403)
        self.assertRedirects(self.client.post(url, {"mode": "live", "revision": 0, "confirm": "on"}), url)
        self.assertEqual(rollout.state().mode, "live")
        event = DiscountRolloutEvent.objects.get()
        self.assertEqual(event.actor_id, self.a.pk)
        self.assertEqual(event.revision, 1)
        self.assertContains(self.client.post(url, {"mode": "disabled", "revision": 0, "confirm": "on"}),
                            "Settings changed")
        self.assertEqual(rollout.state().mode, "live")

    def test_empty_testing_selection_and_service_authorization(self):
        for actor, mode in ((self.b, "live"), (self.a, "testing")):
            with self.assertRaises(EconomyError):
                rollout.configure(actor_id=actor.pk, mode=mode, player_ids=[], sponsor_ids=[], revision=0)
        self.assertEqual(rollout.state().mode, "disabled")
        self.assertFalse(DiscountRolloutEvent.objects.exists())


class DiscountRolloutFlowTests(RedemptionFixture, TestCase):
    def setUp(self):
        self.setup_redemption()

    def change(self, mode, players=None, sponsors=None):
        return rollout.configure(actor_id=self.a.pk, mode=mode,
            player_ids=players or [], sponsor_ids=sponsors or [], revision=rollout.state().revision)

    def test_testing_restricts_players_and_partners_then_live(self):
        self.change("testing", [self.b.pk], [self.sponsors[0].pk])
        award(self.c)
        with self.assertRaises(EconomyError):
            issue_pass(player_id=self.c.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)
        self.assertEqual(balance(self.c), 100000)
        token = self.issue()
        with self.assertRaises(EconomyError):
            self.preview(token, 1)
        self.redeem(self.preview(token)[3])
        self.assertEqual(qr.remaining(self.privilege)[0], 2)
        staff = Client()
        self.staff_login(staff, 1)
        access = self.accesses[1]
        url = reverse("community:partner_discount", args=[access.link_id])
        self.assertEqual(staff.get(url).status_code, 404)
        self.assertEqual(staff.post(reverse("community:partner_discount_preview", args=[access.link_id]),
            json.dumps({"token": qr.token_for(self.issue())}), content_type="application/json").status_code, 400)
        self.change("live")
        self.assertContains(staff.get(url), "Scan discount privilege QR")
        self.use(1)
        self.assertEqual(qr.remaining(self.privilege)[0], 1)
        issue_pass(player_id=self.c.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)
        self.assertEqual(balance(self.c), 80000)

    def test_transition_invalidates_qr_not_privilege_and_disabled_blocks_all(self):
        token = self.issue()
        confirmation = self.preview(token)[3]
        original_expiry = self.privilege.expires_at
        ledger_count = LedgerTransaction.objects.count()
        self.change("disabled")
        token.refresh_from_db()
        self.assertIsNotNone(token.invalidated_at)
        with self.assertRaises(EconomyError):
            self.issue()
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.change("testing", [self.b.pk], [self.sponsors[0].pk])
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)
        self.assertEqual(DiscountPass.objects.get(pk=self.privilege.pk).expires_at, original_expiry)
        self.assertEqual(LedgerTransaction.objects.count(), ledger_count)
        self.assertEqual(balance(self.b), 80000)
        self.assertEqual(DiscountRolloutEvent.objects.count(), 2)

    def test_testing_requires_offer_from_selected_partner(self):
        self.change("testing", [self.c.pk], [self.sponsors[2].pk])
        award(self.c)
        with self.assertRaises(EconomyError):
            issue_pass(player_id=self.c.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)
        self.assertEqual(balance(self.c), 100000)
        self.assertFalse(DiscountPass.objects.filter(player=self.c).exists())

    def test_existing_pass_excluded_from_testing(self):
        self.change("testing", [self.c.pk], [self.sponsors[0].pk])
        with self.assertRaises(EconomyError):
            self.issue()
        self.assertEqual(qr.remaining(self.privilege)[0], 3)
