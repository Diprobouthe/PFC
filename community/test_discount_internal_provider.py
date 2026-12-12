import json
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import discount_redemption as qr, discount_rollout as rollout
from .discount_services import issue_pass, publish_policy, redeemable_discount_offers
from .models import DiscountQR, DiscountRollout, LedgerTransaction, Sponsor, Wallet
from .services import EconomyError
from .test_discount_redemption import RedemptionFixture
from .test_market import MarketFixture
from .tests import award, balance


class InternalProviderTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        DiscountRollout.objects.update_or_create(pk=1, defaults={"mode": "live"})
        self.offer.euro_price = 25
        self.offer.gold_price = 14
        self.offer.bronze_price = 23
        self.offer.save()
        self.policy = publish_policy(actor_id=self.a.pk, tier="gold", cost_units=5000,
            duration_days=7, max_uses=3, max_uses_per_partner=1, enabled=True)
        award(self.b)

    def issue(self, player=None):
        return issue_pass(player_id=(player or self.b).pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)

    def token(self, privilege):
        return qr.issue_qr(player_id=privilege.player_id, pass_id=privilege.pk)

    def preview(self, token, actor=None):
        return qr.preview_internal(actor_id=(actor or self.a).pk, token=qr.token_for(token))

    def confirm(self, confirmation, actor=None):
        return qr.redeem_internal(actor_id=(actor or self.a).pk, confirmation=confirmation)

    def change(self, mode, players=None, internal=False):
        return rollout.configure(actor_id=self.a.pk, mode=mode, player_ids=players or [],
            sponsor_ids=[], revision=rollout.state().revision, internal_testing=internal)

    def login(self, client, code):
        session = client.session
        session["player_codename"] = code
        session.save()

    def test_internal_offer_alone_allows_issuance_and_confirm_without_economic_mutation(self):
        self.assertEqual(list(redeemable_discount_offers(rollout=rollout.state())), [self.offer])
        self.assertFalse(Sponsor.objects.exists())
        privilege = self.issue()
        self.assertEqual(balance(self.b), 95000)
        ledger = LedgerTransaction.objects.count()
        wallet_balances = list(Wallet.objects.order_by("pk").values_list("pk", "balance_units"))
        token = self.token(privilege)
        _, total, provider, confirmation = self.preview(token)
        self.assertEqual((total, provider), (3, 1))
        self.assertEqual(qr.remaining(privilege, internal=True), (3, 1))
        used = self.confirm(confirmation)
        self.assertEqual(used.internal_actor_id, self.a.pk)
        self.assertIsNone(used.sponsor_id)
        self.assertIsNotNone(used.redeemed_at)
        self.assertEqual(qr.remaining(privilege, internal=True), (2, 0))
        self.assertEqual(LedgerTransaction.objects.count(), ledger)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("pk", "balance_units")), wallet_balances)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)
        self.assertFalse(self.offer.orders.exists())
        self.assertFalse(Sponsor.objects.exists())
        with self.assertRaises(EconomyError):
            self.confirm(confirmation)
        # Another manager shares the same internal-provider cap.
        with override_settings(COMMUNITY_MARKET_MANAGER_IDS=f"{self.a.pk},{self.c.pk}"):
            with self.assertRaises(EconomyError):
                self.preview(self.token(privilege), self.c)

    def test_unpublished_offer_blocks_issuance_or_redemption(self):
        self.offer.is_active = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.issue()
        self.assertEqual(balance(self.b), 100000)
        self.offer.is_active = True
        self.offer.save()
        privilege = self.issue()
        token = self.token(privilege)
        confirmation = self.preview(token)[3]
        self.offer.is_active = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.confirm(confirmation)
        self.assertEqual(qr.remaining(privilege)[0], 3)

    def test_testing_can_select_internal_only_and_disabled_still_blocks(self):
        self.change("disabled")
        with self.assertRaises(EconomyError):
            self.issue()
        self.change("testing", [self.b.pk], internal=True)
        privilege = self.issue()
        award(self.c)
        with self.assertRaises(EconomyError):
            self.issue(self.c)
        token = self.token(privilege)
        confirmation = self.preview(token)[3]
        self.change("disabled")
        with self.assertRaises(EconomyError):
            self.confirm(confirmation)
        self.change("testing", [self.b.pk], internal=True)
        with self.assertRaises(EconomyError):
            self.confirm(confirmation)
        self.confirm(self.preview(self.token(privilege))[3])
        self.assertEqual(qr.remaining(privilege)[0], 2)

    def test_manager_only_preview_confirmation_and_expiry(self):
        privilege = self.issue()
        token = self.token(privilege)
        with self.assertRaises(EconomyError):
            self.preview(token, self.c)
        confirmation = self.preview(token)[3]
        with override_settings(COMMUNITY_MARKET_MANAGER_IDS=f"{self.a.pk},{self.c.pk}"):
            with self.assertRaises(EconomyError):
                self.confirm(confirmation, self.c)
        with patch("community.discount_redemption.timezone.now",
                   return_value=token.expires_at + timedelta(seconds=1)):
            with self.assertRaises(EconomyError):
                self.confirm(confirmation)
        self.assertEqual(qr.remaining(privilege)[0], 3)

    def test_web_flow_manager_access_and_csrf(self):
        player = Client()
        self.login(player, self.cb)
        self.assertContains(player.get(reverse("community:discount_privileges")), "πετΑ")
        self.assertContains(player.get(reverse("community:discount_privileges")), "Activate")
        privilege = self.issue()
        token = self.token(privilege)
        desk = reverse("community:discount_internal_desk")
        preview_url = reverse("community:discount_internal_preview")
        confirm_url = reverse("community:discount_internal_confirm")
        body = json.dumps({"token": qr.token_for(token)})
        self.assertEqual(player.get(desk).status_code, 404)
        self.assertEqual(player.post(preview_url, body, content_type="application/json").status_code, 404)
        manager = Client()
        self.login(manager, self.ca)
        self.assertContains(manager.get(desk), "Scan discount privilege QR")
        self.assertEqual(manager.get(preview_url).status_code, 405)
        data = manager.post(preview_url, body, content_type="application/json").json()
        self.assertTrue(data["ok"])
        self.assertIn("πετΑ", data["team_name"])
        strict = Client(enforce_csrf_checks=True)
        self.login(strict, self.ca)
        self.assertEqual(strict.post(confirm_url, {"confirmation": data["confirmation"]}).status_code, 403)
        self.assertRedirects(manager.post(confirm_url, {"confirmation": data["confirmation"]}), desk)
        self.assertEqual(qr.remaining(privilege)[0], 2)


class InternalExternalProviderTests(RedemptionFixture, TestCase):
    def setUp(self):
        self.setup_redemption(total=3, per_partner=1)
        self.internal_offer = type(self.offer).objects.create(title="πετΑ hoodie", description="Internal",
            category="product", price_units=30000, available_quantity=2, euro_price=25, gold_price=14,
            created_by=self.a, updated_by=self.a)

    def test_provider_caps_independent_and_qr_cannot_cross_confirmation_scope(self):
        token = self.issue()
        internal = qr.preview_internal(actor_id=self.a.pk, token=qr.token_for(token))[3]
        external = self.preview(token)[3]
        with self.assertRaises(EconomyError):
            self.redeem(internal)
        with self.assertRaises(EconomyError):
            qr.redeem_internal(actor_id=self.a.pk, confirmation=external)
        qr.redeem_internal(actor_id=self.a.pk, confirmation=internal)
        with self.assertRaises(EconomyError):
            self.redeem(external)
        self.use(0)
        self.assertEqual(qr.remaining(self.privilege, internal=True), (1, 0))
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (1, 0))
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[1].pk), (1, 1))
        self.use(1)
        self.assertEqual(qr.remaining(self.privilege)[0], 0)

    def test_testing_external_only_excludes_internal_provider(self):
        rollout.configure(actor_id=self.a.pk, mode="testing", player_ids=[self.b.pk],
            sponsor_ids=[self.sponsors[0].pk], revision=rollout.state().revision)
        self.assertNotIn(self.internal_offer, redeemable_discount_offers(rollout=rollout.state()))
        token = self.issue()
        with self.assertRaises(EconomyError):
            qr.preview_internal(actor_id=self.a.pk, token=qr.token_for(token))
        self.redeem(self.preview(token)[3])
        self.assertEqual(qr.remaining(self.privilege)[0], 2)
