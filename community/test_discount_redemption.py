import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import discount_redemption as qr
from .discount_services import issue_pass, publish_policy
from .models import DiscountQR, LedgerTransaction, MarketOffer, RewardPolicy, Sponsor, Wallet
from .partner_access import configure_access, SESSION_KEY
from .services import EconomyError
from .test_market import MarketFixture
from .models import DiscountRollout
from contextlib import contextmanager


@contextmanager
def disabled_rollout():
    DiscountRollout.objects.filter(pk=1).update(mode="disabled")
    try:
        yield
    finally:
        DiscountRollout.objects.filter(pk=1).update(mode="live")

from .tests import award, balance


class RedemptionFixture(MarketFixture):
    def setup_redemption(self, total=3, per_partner=2):
        self.setup_market()
        DiscountRollout.objects.update_or_create(pk=1, defaults={"mode": "live"})
        self.sponsors = [Sponsor.objects.create(name=f"Discount partner {i}") for i in range(3)]
        self.offer.sponsor = self.sponsors[0]
        self.offer.euro_price = 10
        self.offer.gold_price = 6
        self.offer.save()
        self.offer2 = MarketOffer.objects.create(title="Other provider", description="Other",
            category="product", price_units=40000, available_quantity=2, sponsor=self.sponsors[1],
            euro_price=20, gold_price=12, created_by=self.a, updated_by=self.a)
        for sponsor in self.sponsors:
            configure_access(sponsor, pin="12345678")
        self.accesses = [sponsor.partner_access for sponsor in self.sponsors]
        self.policy = publish_policy(actor_id=self.a.pk, tier="gold", cost_units=20000,
            duration_days=7, max_uses=total, max_uses_per_partner=per_partner, enabled=True)
        award(self.b)
        self.privilege = issue_pass(player_id=self.b.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)

    def issue(self):
        return qr.issue_qr(player_id=self.b.pk, pass_id=self.privilege.pk)

    def preview(self, token, index=0):
        access = self.accesses[index]
        return qr.preview(access_id=access.pk, version=access.version, token=qr.token_for(token))

    def redeem(self, confirmation, index=0):
        access = self.accesses[index]
        return qr.redeem(access_id=access.pk, version=access.version, confirmation=confirmation)

    def use(self, index=0):
        token = self.issue()
        return self.redeem(self.preview(token, index)[3], index)

    def player_login(self, client, code):
        session = client.session
        session["player_codename"] = code
        session.save()

    def staff_login(self, client, index=0):
        access = self.accesses[index]
        session = client.session
        session[SESSION_KEY] = {"link": str(access.link_id), "version": access.version,
            "expires": timezone.now().timestamp() + 3600}
        session.save()


class DiscountRedemptionTests(RedemptionFixture, TestCase):
    def setUp(self):
        self.setup_redemption()

    def test_expiry_and_replacement_do_not_consume(self):
        first = self.issue()
        confirmation = self.preview(first)[3]
        second = self.issue()
        self.assertNotEqual(first.pk, second.pk)
        first.refresh_from_db()
        self.assertIsNotNone(first.invalidated_at)
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        with self.assertRaises(EconomyError):
            self.preview(first)
        with patch("community.discount_redemption.timezone.now",
                   return_value=second.expires_at + timedelta(seconds=1)):
            with self.assertRaises(EconomyError):
                self.preview(second)
            third = self.issue()
        self.assertNotEqual(second.pk, third.pk)
        self.assertEqual(qr.remaining(self.privilege), (3, None))
        self.assertFalse(DiscountQR.objects.filter(redeemed_at__isnull=False).exists())
        self.assertEqual(balance(self.b), 80000)

    def test_confirmation_only_and_no_economic_mutation(self):
        before = list(Wallet.objects.order_by("pk").values_list("pk", "balance_units"))
        ledger = LedgerTransaction.objects.count()
        token = self.issue()
        _, total, partner, confirmation = self.preview(token)
        self.assertEqual((total, partner), (3, 2))
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (3, 2))
        with self.assertRaises(EconomyError):
            self.redeem(confirmation, 1)
        self.redeem(confirmation)
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (2, 1))
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 1)
        self.assertEqual(LedgerTransaction.objects.count(), ledger)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("pk", "balance_units")), before)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)
        self.assertFalse(self.offer.orders.exists())

    def test_partner_limits_and_total_exhaustion(self):
        self.use()
        self.use()
        token = self.issue()
        with self.assertRaises(EconomyError):
            self.preview(token, 0)
        with self.assertRaises(EconomyError):
            self.preview(token, 2)
        self.redeem(self.preview(token, 1)[3], 1)
        self.assertEqual(qr.remaining(self.privilege)[0], 0)
        with self.assertRaises(EconomyError):
            self.issue()
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 3)

    def test_policy_revision_does_not_change_limits(self):
        publish_policy(actor_id=self.a.pk, tier="gold", cost_units=1000, duration_days=1,
            max_uses=1, max_uses_per_partner=1, enabled=False)
        self.use()
        self.use()
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (1, 0))

    def test_gate_owner_expired_and_revoked_access(self):
        with self.assertRaises(EconomyError):
            qr.issue_qr(player_id=self.c.pk, pass_id=self.privilege.pk)
        token = self.issue()
        confirmation = self.preview(token)[3]
        with disabled_rollout():
            for operation in (self.issue, lambda: self.preview(token), lambda: self.redeem(confirmation)):
                with self.assertRaises(EconomyError):
                    operation()
        with patch("community.discount_redemption.timezone.now",
                   return_value=self.privilege.expires_at):
            with self.assertRaises(EconomyError):
                self.issue()
        configure_access(self.sponsors[0], invalidate=True)
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)

    def test_current_partner_offers_required_at_confirmation(self):
        token = self.issue()
        confirmation = self.preview(token)[3]
        self.offer.is_active = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)

    def test_view_flow_csrf_and_scanner_scope(self):
        player = Client()
        self.player_login(player, self.cb)
        url = reverse("community:discount_qr", args=[self.privilege.pk])
        self.assertEqual(player.get(url).status_code, 405)
        self.assertContains(player.post(url), "data:image/png;base64,")
        token = DiscountQR.objects.get(privilege=self.privilege)
        staff = Client()
        access = self.accesses[0]
        desk = reverse("community:partner_discount", args=[access.link_id])
        preview_url = reverse("community:partner_discount_preview", args=[access.link_id])
        confirm_url = reverse("community:partner_discount_confirm", args=[access.link_id])
        body = json.dumps({"token": qr.token_for(token)})
        self.assertEqual(staff.post(preview_url, body, content_type="application/json").status_code, 403)
        self.staff_login(staff)
        self.assertContains(staff.get(desk), "Scan discount privilege QR")
        self.assertEqual(staff.get(preview_url).status_code, 405)
        self.assertEqual(staff.get(confirm_url).status_code, 405)
        data = staff.post(preview_url, body, content_type="application/json").json()
        self.assertTrue(data["ok"])
        self.assertIn("Gold", data["team_name"])
        self.assertNotIn("balance", data)
        strict = Client(enforce_csrf_checks=True)
        self.staff_login(strict)
        self.assertEqual(strict.post(confirm_url, {"confirmation": data["confirmation"]}).status_code, 403)
        self.assertRedirects(staff.post(confirm_url, {"confirmation": data["confirmation"]}), desk)
        self.assertEqual(qr.remaining(self.privilege)[0], 2)
        self.assertContains(staff.get(desk), "Gold")
        self.assertEqual(staff.post(preview_url, body, content_type="application/json").status_code, 400)


    def test_staff_browser_discount_confirmation_with_csrf(self):
        # A partner follows the desk link and signs in with only the Staff PIN.
        staff = Client(enforce_csrf_checks=True)
        access = self.accesses[0]
        login_url = reverse("community:partner", args=[access.link_id])
        desk = reverse("community:partner_discount", args=[access.link_id])
        preview_url = reverse("community:partner_discount_preview", args=[access.link_id])
        confirm_url = reverse("community:partner_discount_confirm", args=[access.link_id])
        origin = "https://testserver"

        self.assertEqual(staff.get(login_url, secure=True).status_code, 200)
        login = staff.post(login_url, {"action": "login", "pin": "12345678",
            "csrfmiddlewaretoken": staff.cookies["csrftoken"].value},
            secure=True, HTTP_ORIGIN=origin)
        self.assertEqual(login.status_code, 302)
        page = staff.get(desk, secure=True)
        self.assertContains(page, "Scan discount privilege QR")
        # Django's test client does not derive Origin from HTML policies.
        # Assert both policy sources so real browser form submissions retain Origin.
        self.assertEqual(page["Referrer-Policy"], "same-origin")
        self.assertContains(page, 'name="referrer" content="same-origin"')
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        csrf = staff.cookies["csrftoken"].value
        token = self.issue()
        preview = staff.post(preview_url, json.dumps({"token": qr.token_for(token)}),
            content_type="application/json", secure=True, HTTP_ORIGIN=origin,
            HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.json()["ok"])
        payload = {"confirmation": preview.json()["confirmation"], "csrfmiddlewaretoken": csrf}

        for invalid_origin in ("null", "https://untrusted.example"):
            with self.subTest(origin=invalid_origin):
                self.assertEqual(staff.post(confirm_url, payload,
                    secure=True, HTTP_ORIGIN=invalid_origin).status_code, 403)
        self.assertEqual(staff.post(confirm_url, {"confirmation": payload["confirmation"]},
            secure=True, HTTP_ORIGIN=origin).status_code, 403)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)

        response = staff.post(confirm_url, payload, secure=True, HTTP_ORIGIN=origin)
        self.assertRedirects(response, desk, fetch_redirect_response=False)
        token.refresh_from_db()
        self.assertIsNotNone(token.redeemed_at)
        self.assertEqual(qr.remaining(self.privilege)[0], 2)
        self.assertEqual(staff.post(confirm_url, payload, secure=True,
            HTTP_ORIGIN=origin).status_code, 302)
        self.assertEqual(qr.remaining(self.privilege)[0], 2)


class UnlimitedDiscountRedemptionTests(RedemptionFixture, TestCase):
    def test_unlimited_total_and_per_partner(self):
        self.setup_redemption(total=None, per_partner=None)
        for _ in range(4):
            self.use()
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (None, None))
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 4)


class DiscountRedemptionConcurrencyTests(RedemptionFixture, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row locking requires PostgreSQL")
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now() - timedelta(days=1)})
        self.setup_redemption(total=1, per_partner=1)

    def test_same_qr_concurrent_confirm_at_two_partners(self):
        token = self.issue()
        confirmations = [self.preview(token, i)[3] for i in (0, 1)]
        barrier = Barrier(2)
        def run(index):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                self.redeem(confirmations[index], index)
                return True
            except EconomyError:
                return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(run, (0, 1))), [False, True])
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 1)
        self.assertEqual(qr.remaining(self.privilege)[0], 0)
