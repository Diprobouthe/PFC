import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone

from .test_market import MarketFixture
from .models import DiscountRollout, RewardPolicy
from . import discount_redemption as qr
from contextlib import contextmanager


@contextmanager
def disabled_rollout():
    DiscountRollout.objects.filter(pk=1).update(mode="disabled")
    try:
        yield
    finally:
        DiscountRollout.objects.filter(pk=1).update(mode="live")

from .tests import award, balance
from .models import DiscountPass, DiscountPolicy, LedgerTransaction, Wallet, Sponsor
from .partner_access import configure_access
from .discount_services import issue_pass, publish_policy
from .services import EconomyError, EventConflict, InsufficientFunds, reverse_transaction


class DiscountPassFixture(MarketFixture):
    def setup_passes(self):
        self.setup_market()
        DiscountRollout.objects.update_or_create(pk=1, defaults={"mode": "live"})
        sponsor = Sponsor.objects.create(name="Privilege test partner")
        configure_access(sponsor, pin="12345678")
        self.offer.sponsor = sponsor
        self.offer.euro_price = Decimal("10")
        self.offer.bronze_price = Decimal("9")
        self.offer.silver_price = Decimal("8")
        self.offer.gold_price = Decimal("6")
        self.offer.save()
        self.policy = self.publish()

    def publish(self, **kwargs):
        terms = dict(actor_id=self.a.pk, tier="gold", cost_units=20000,
                     duration_days=7, max_uses=5, max_uses_per_partner=2, enabled=True)
        terms.update(kwargs)
        return publish_policy(**terms)

    def issue(self, **kwargs):
        terms = dict(player_id=self.b.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)
        terms.update(kwargs)
        return issue_pass(**terms)

    def login(self, code, client=None):
        client = client or self.client
        session = client.session
        session["player_codename"] = code
        session.save()

class DiscountPassTests(DiscountPassFixture, TestCase):
    def setUp(self):
        self.setup_passes()

    def test_issue_burn_and_exact_retry(self):
        award(self.b)
        reference = uuid.uuid4()
        before_stock = self.offer.available_quantity
        privilege = self.issue(pass_id=reference)
        self.assertEqual(self.issue(pass_id=reference).pk, privilege.pk)
        self.assertEqual(balance(self.b), 80000)
        self.assertEqual(Wallet.objects.get(kind="issuer").balance_units, -80000)
        self.assertEqual(DiscountPass.objects.count(), 1)
        burn = LedgerTransaction.objects.get(source_type="discount_pass")
        self.assertEqual(burn.kind, LedgerTransaction.Kind.BURN)
        self.assertEqual(burn.source_id, str(reference))
        self.assertEqual(burn.entries.count(), 2)
        self.assertEqual(sorted(burn.entries.values_list("delta_units", flat=True)), [-20000, 20000])
        self.assertFalse(Wallet.objects.filter(kind__in=["sponsor", "treasury"]).exists())
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, before_stock)
        self.assertEqual(self.offer.orders.count(), 0)
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=burn.pk, reason="not reversible")
        with self.assertRaises(EventConflict):
            self.issue(pass_id=reference, player_id=self.c.pk)

    def test_snapshot_and_stale_policy(self):
        award(self.b)
        award(self.c)
        privilege = self.issue()
        later = self.publish(cost_units=10000, duration_days=2, max_uses=1, max_uses_per_partner=None)
        with self.assertRaises(EconomyError):
            self.issue(player_id=self.c.pk)
        self.assertEqual(balance(self.c), 100000)
        privilege.refresh_from_db()
        self.assertEqual(privilege.cost_units, 20000)
        self.assertEqual(privilege.duration_days, 7)
        self.assertEqual(privilege.expires_at - privilege.issued_at, timedelta(days=7))
        self.assertEqual(privilege.max_uses, 5)
        self.assertEqual(privilege.max_uses_per_partner, 2)
        privilege.duration_days = 99
        with self.assertRaises(ValueError):
            privilege.save()
        other = self.issue(player_id=self.c.pk, policy_id=later.pk)
        self.assertEqual(other.cost_units, 10000)
        self.assertEqual(other.duration_days, 2)
        self.assertEqual(balance(self.c), 90000)
        self.publish(enabled=False)
        self.assertEqual(self.issue(pass_id=other.pk, player_id=self.c.pk, policy_id=later.pk).pk, other.pk)
        with self.assertRaises(EconomyError):
            self.issue(player_id=self.a.pk, policy_id=later.pk)

    def test_disabled_gate_insufficient_funds_and_no_offers(self):
        with disabled_rollout():
            with self.assertRaises(EconomyError):
                self.issue()
        self.assertFalse(DiscountPass.objects.exists())
        with self.assertRaises(InsufficientFunds):
            self.issue()
        self.assertFalse(DiscountPass.objects.exists())
        self.assertFalse(LedgerTransaction.objects.exists())
        award(self.b)
        self.offer.is_active = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.issue()
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(DiscountPass.objects.exists())

    def test_cannot_burn_into_network_without_authorized_partner(self):
        award(self.b)
        configure_access(self.offer.sponsor, revoke=True)
        with self.assertRaises(EconomyError):
            self.issue()
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(DiscountPass.objects.exists())

    def test_multiple_active_passes_same_and_different_tiers(self):
        award(self.b)
        first = self.issue()
        second = self.issue()
        bronze = self.publish(tier="bronze", cost_units=10000)
        third = self.issue(policy_id=bronze.pk)
        self.assertEqual(len({first.pk, second.pk, third.pk}), 3)
        self.assertEqual(self.issue(pass_id=second.pk).pk, second.pk)
        self.assertEqual(balance(self.b), 50000)
        self.assertEqual(LedgerTransaction.objects.filter(source_type="discount_pass").count(), 3)
        with self.assertRaises(EventConflict):
            self.issue(pass_id=second.pk, policy_id=bronze.pk)
        self.login(self.cb)
        page = self.client.get(reverse("community:discount_privileges"))
        self.assertEqual({row["pass"].pk for row in page.context["active_rows"]},
                         {first.pk, second.pk, third.pk})
        self.assertContains(page, reverse("community:discount_qr", args=[first.pk]))
        self.assertContains(page, reverse("community:discount_qr", args=[second.pk]))

    def test_independent_qr_and_history(self):
        award(self.b)
        policy = self.publish(max_uses=1, max_uses_per_partner=1)
        first, second, expired = [self.issue(policy_id=policy.pk) for _ in range(3)]
        now = timezone.now()
        DiscountPass.objects.filter(pk=expired.pk).update(
            issued_at=now-timedelta(days=8), expires_at=now-timedelta(days=1))
        one = qr.issue_qr(player_id=self.b.pk, pass_id=first.pk)
        two = qr.issue_qr(player_id=self.b.pk, pass_id=second.pk)
        access = self.offer.sponsor.partner_access
        confirmation = qr.preview(access_id=access.pk, version=access.version, token=qr.token_for(one))[3]
        qr.redeem(access_id=access.pk, version=access.version, confirmation=confirmation)
        two.refresh_from_db()
        self.assertIsNone(two.invalidated_at)
        self.assertEqual(qr.remaining(first)[0], 0)
        self.assertEqual(qr.remaining(second)[0], 1)
        with self.assertRaises(EconomyError):
            qr.redeem(access_id=access.pk, version=access.version, confirmation=confirmation)
        with self.assertRaises(EconomyError):
            qr.issue_qr(player_id=self.c.pk, pass_id=second.pk)
        self.login(self.cb)
        page = self.client.get(reverse("community:discount_privileges"))
        self.assertEqual([row["pass"].pk for row in page.context["active_rows"]], [second.pk])
        self.assertEqual({row["pass"].pk: row["exhausted"] for row in page.context["history"]},
                         {first.pk: True, expired.pk: False})
        self.assertEqual(balance(self.b), 40000)

    def test_personal_preview_post_confirmation_and_gate(self):
        preview = reverse("community:discount_privileges")
        activate = reverse("community:discount_activate")
        self.assertEqual(self.client.get(preview).status_code, 404)
        self.login(self.cb)
        award(self.b)
        data = {"pass_id": uuid.uuid4(), "policy_id": self.policy.pk, "confirm": "on"}
        with disabled_rollout():
            page = self.client.get(preview)
            self.assertContains(page, "Preview only")
            self.assertNotContains(page, 'action="'+activate+'"')
            self.assertRedirects(self.client.post(activate, data), preview)
        self.assertEqual(balance(self.b), 100000)
        page = self.client.get(preview)
        for label in ("Bronze", "Silver", "Gold", "Regular price", self.offer.title):
            self.assertContains(page, label)
        self.assertContains(page, "10.00")
        self.assertContains(page, "6.00")
        self.assertEqual(self.client.get(activate).status_code, 405)
        self.assertRedirects(self.client.post(activate, dict(data, confirm="")), preview)
        self.assertFalse(DiscountPass.objects.exists())
        csrf_client = Client(enforce_csrf_checks=True)
        self.login(self.cb, csrf_client)
        self.assertEqual(csrf_client.post(activate, data).status_code, 403)
        self.assertRedirects(self.client.post(activate, data), preview)
        self.assertContains(self.client.get(preview), "Active privilege")
        self.login(self.cc)
        self.assertNotContains(self.client.get(preview), "Active privilege")
        self.assertEqual(DiscountPass.objects.get().player_id, self.b.pk)
        with self.assertRaises(EconomyError):
            self.publish(actor_id=self.b.pk)


class DiscountPassConcurrencyTests(DiscountPassFixture, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now() - timedelta(days=1)})
        self.setup_passes()
        award(self.b)

    def test_parallel_retries_and_independent_activations_respect_balance(self):
        def race(references):
            barrier = Barrier(2)
            def run(reference):
                close_old_connections()
                try:
                    barrier.wait(timeout=10)
                    return self.issue(pass_id=reference).pk
                except InsufficientFunds:
                    return "insufficient"
                finally:
                    close_old_connections()
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(run, ref) for ref in references]
                return [future.result(timeout=30) for future in futures]

        ref = uuid.uuid4()
        self.assertEqual(race([ref, ref]), [ref, ref])
        for _ in range(3):
            self.issue()
        refs = [uuid.uuid4(), uuid.uuid4()]
        outcomes = race(refs)
        self.assertIn("insufficient", outcomes)
        self.assertEqual(sum(outcome in refs for outcome in outcomes), 1)
        self.assertEqual(balance(self.b), 0)
        self.assertEqual(DiscountPass.objects.count(), 5)
        self.assertEqual(LedgerTransaction.objects.filter(source_type="discount_pass").count(), 5)
