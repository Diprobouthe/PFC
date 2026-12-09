import uuid
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from invites.models import Invitation, TeamBuildSession
from .test_market import MarketFixture
from .tests import balance
from .models import CollectivePurchase, MarketOrder, Wallet
from .collective_services import start_purchase, respond_invite, contribute, cancel, expire_purchases
from .services import EconomyError
from .market_services import close_order


class CollectivePurchaseTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.offer.collective_enabled = True
        self.offer.save()

    def create(self):
        group, invites = start_purchase(actor_id=self.a.pk, purchase_id=uuid.uuid4(),
            offer_id=self.offer.pk, revision=self.offer.updated_at, recipients=[self.b.pk])
        return group, invites[0]

    def ready(self):
        group, invite = self.create()
        respond_invite(token=invite.token, actor_id=self.b.pk, accept=True)
        return group

    def pay(self, group, player, units):
        return contribute(purchase_id=group.pk, actor_id=player.pk, units=units)

    def test_existing_team_never_mutated_and_invite_does_not_charge(self):
        original = self.b.team_id
        group, invite = self.create()
        respond_invite(token=invite.token, actor_id=self.b.pk, accept=True)
        self.b.refresh_from_db()
        group.session.refresh_from_db()
        self.assertEqual(self.b.team_id, original)
        self.assertIsNone(group.session.created_team_id)
        self.assertEqual(group.session.status, TeamBuildSession.SESSION_COMPLETE)
        self.assertFalse(group.contributions.exists())

    def test_purchase_unequal_contributions_refund_exact_sources(self):
        group = self.ready()
        self.pay(group, self.a, 15000)
        self.pay(group, self.a, 15000)
        self.assertEqual(balance(self.a), 85000)
        self.assertFalse(MarketOrder.objects.exists())
        group = self.pay(group, self.b, 25000)
        self.assertEqual(group.status, CollectivePurchase.Status.PURCHASED)
        self.assertEqual(balance(self.b), 75000)
        self.assertEqual(self.treasury(), 40000)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 1)
        close_order(actor_id=self.a.pk, order_id=group.order_id, action="refund", reason="Unavailable")
        close_order(actor_id=self.a.pk, order_id=group.order_id, action="refund", reason="Retry")
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(self.treasury(), 0)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)

    def test_outsider_cannot_contribute_or_cancel(self):
        group = self.ready()
        with self.assertRaises(EconomyError):
            self.pay(group, self.c, 1000)
        with self.assertRaises(EconomyError):
            cancel(purchase_id=group.pk, actor_id=self.c.pk)

    def test_cancel_returns_only_original_contributions(self):
        group = self.ready()
        self.pay(group, self.b, 12000)
        cancel(purchase_id=group.pk, actor_id=self.a.pk)
        cancel(purchase_id=group.pk, actor_id=self.a.pk)
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(MarketOrder.objects.exists())
        self.assertEqual(Wallet.objects.get(key=f"escrow:collective:{group.pk}").balance_units, 0)

    def test_expiry_returns_funds(self):
        group = self.ready()
        self.pay(group, self.a, 20000)
        CollectivePurchase.objects.filter(pk=group.pk).update(deadline=timezone.now()-timedelta(seconds=1))
        self.assertEqual(expire_purchases(), 1)
        self.assertEqual(balance(self.a), 100000)

    def test_declined_invitation_cancels(self):
        group, invite = self.create()
        respond_invite(token=invite.token, actor_id=self.b.pk, accept=False)
        group.refresh_from_db()
        self.assertEqual(group.status, CollectivePurchase.Status.CANCELLED)
        self.assertFalse(group.contributions.exists())

    def test_changed_offer_cannot_charge_last_member(self):
        group = self.ready()
        self.pay(group, self.a, 10000)
        self.offer.price_units = 50000
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.pay(group, self.b, 30000)
        self.assertFalse(MarketOrder.objects.exists())
        cancel(purchase_id=group.pk, actor_id=self.a.pk)
        self.assertEqual(balance(self.a), 100000)

    def test_no_payment_before_full_roster_and_no_overfund(self):
        group, invite = self.create()
        with self.assertRaises(EconomyError):
            self.pay(group, self.a, 10000)
        respond_invite(token=invite.token, actor_id=self.b.pk, accept=True)
        with self.assertRaises(EconomyError):
            self.pay(group, self.a, 40000)
        self.pay(group, self.a, 10000)
        with self.assertRaises(EconomyError):
            self.pay(group, self.b, 20000)
        self.assertFalse(MarketOrder.objects.exists())

    def test_offer_opt_in_required(self):
        self.offer.collective_enabled = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.create()
