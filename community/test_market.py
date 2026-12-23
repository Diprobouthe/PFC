import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from friendly_games.models import PlayerCodename
from .models import CommunityTask, LedgerTransaction, MarketOffer, MarketOrder, RewardPolicy, Wallet
from .services import EconomyError, EventConflict, InsufficientFunds, reverse_transaction
from .market_services import purchase, close_order, burn_credits, treasury_summary
from .task_services import create_task, start_build, respond_invite, transition
from .tests import make_players, balance, award


class MarketFixture:
    def setup_market(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [
            PlayerCodename.objects.get_or_create(player=p)[0].codename
            for p in (self.a, self.b, self.c)]
        config = override_settings(
            COMMUNITY_ECONOMY_ENABLED=True,
            COMMUNITY_PILOT_PLAYER_IDS=",".join(str(p.pk) for p in (self.a, self.b, self.c)),
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=1)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens",
            COMMUNITY_MARKET_MANAGER_IDS=str(self.a.pk),
        )
        config.enable()
        self.addCleanup(config.disable)
        self.offer = MarketOffer.objects.create(title="Club jersey", description="Size M",
            category="product", price_units=40000, available_quantity=2,
            created_by=self.a, updated_by=self.a)

    def buy(self, player=None, order_id=None, revision=None):
        return purchase(buyer_id=(player or self.b).pk, order_id=order_id or uuid.uuid4(),
                        offer_id=self.offer.pk, revision=revision or self.offer.updated_at)

    def close(self, order, action="deliver"):
        return close_order(actor_id=self.a.pk, order_id=order.pk, action=action,
                           reason="Unavailable" if action=="refund" else "")

    def treasury(self):
        return Wallet.objects.get(kind="treasury").balance_units


class MarketTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()

    def login(self, code, client=None):
        client = client or self.client
        session = client.session
        session["player_codename"] = code
        session.save()

    def create_treasury_task(self, actor=None, units=30000):
        return create_task(actor_id=(actor or self.a).pk, task_id=uuid.uuid4(),
            title="Court gravel", description="Restore court", category="maintenance",
            deadline=timezone.now()+timedelta(days=1), team_size=2,
            reward_units=units, treasury_funded=True)

    def test_purchase_replay_stock_and_supply(self):
        pk = uuid.uuid4()
        order = self.buy(order_id=pk)
        self.assertEqual(self.buy(order_id=pk).pk, order.pk)
        with self.assertRaises(EventConflict):
            self.buy(player=self.c, order_id=pk)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 1)
        self.assertEqual(balance(self.b), 60000)
        self.assertEqual(self.treasury(), 40000)
        self.assertEqual(treasury_summary(), {"outstanding": 100000, "players": 60000,
            "sponsors": 0, "escrow": 0, "treasury": 40000, "pending": 40000, "available": 0})

    def test_refund_releases_stock_once_even_after_price_change(self):
        order = self.buy()
        self.offer.refresh_from_db()
        self.offer.price_units = 90000
        self.offer.save()
        self.close(order, "refund")
        self.close(order, "refund")
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(self.treasury(), 0)
        self.assertEqual(MarketOrder.objects.get(pk=order.pk).status, "refunded")
        with self.assertRaises(EconomyError):
            self.close(order, "deliver")

    def test_insufficient_credit_rolls_back_order_stock_and_initial(self):
        self.offer.price_units = 101000
        self.offer.save()
        with self.assertRaises(InsufficientFunds):
            self.buy()
        self.assertFalse(MarketOrder.objects.exists())
        self.assertFalse(Wallet.objects.exists())
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)

    def test_stale_expired_unpublished_and_sold_out_offer(self):
        old = self.offer.updated_at
        self.offer.price_units = 45000
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.buy(revision=old)
        self.offer.expires_at = timezone.now()-timedelta(seconds=1)
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.buy()
        self.offer.expires_at = None
        self.offer.is_active = False
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.buy()
        self.offer.is_active = True
        self.offer.available_quantity = 0
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.buy()
        self.assertFalse(MarketOrder.objects.exists())

    def test_refund_liability_cannot_be_burned_or_spent(self):
        order = self.buy()
        with self.assertRaises(InsufficientFunds):
            burn_credits(actor_id=self.a.pk, burn_id=uuid.uuid4(), units=1, reason="test")
        with self.assertRaises(InsufficientFunds):
            self.create_treasury_task()
        self.assertFalse(CommunityTask.objects.exists())
        self.close(order)
        self.assertEqual(treasury_summary()["available"], 40000)
        bid = uuid.uuid4()
        burn_credits(actor_id=self.a.pk, burn_id=bid, units=10000, reason="Retirement")
        burn_credits(actor_id=self.a.pk, burn_id=bid, units=10000, reason="Retirement")
        self.assertEqual(self.treasury(), 30000)
        self.assertEqual(treasury_summary()["outstanding"], 90000)
        with self.assertRaises(EconomyError):
            self.close(order, "refund")

    def test_treasury_task_settle_without_minting_bonus(self):
        self.close(self.buy())
        task = self.create_treasury_task()
        with self.assertRaises(EconomyError):
            start_build(task_id=task.pk, actor_id=self.a.pk, recipients=[self.b.pk])
        with self.assertRaises(EconomyError):
            start_build(task_id=task.pk, actor_id=self.b.pk, recipients=[self.a.pk])
        self.assertTrue(task.treasury_funded)
        self.assertEqual(task.bonus_bps, 0)
        self.assertEqual(self.treasury(), 10000)
        self.assertEqual(treasury_summary()["escrow"], 30000)
        # Both recipient initial wallets are initialized before settlement.
        award(self.c)
        outstanding = treasury_summary()["outstanding"]
        _, invites = start_build(task_id=task.pk, actor_id=self.b.pk, recipients=[self.c.pk])
        respond_invite(token=invites[0].token, actor_id=self.c.pk, accept=True)
        transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(balance(self.b), 75000)
        self.assertEqual(balance(self.c), 115000)
        self.assertEqual(treasury_summary()["outstanding"], outstanding)
        self.assertEqual(treasury_summary()["escrow"], 0)

    def test_treasury_initiator_can_organize_without_paid_place(self):
        self.close(self.buy())
        task = self.create_treasury_task()
        session, invites = start_build(task_id=task.pk, actor_id=self.a.pk,
                                       recipients=[self.b.pk,self.c.pk], include_creator=False)
        self.assertFalse(session.include_creator)
        self.assertEqual(session.accepted_count, 0)
        for inv in invites:
            respond_invite(token=inv.token, actor_id=inv.recipient_id, accept=True)
        transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(task.bonus_bps, 0)
        self.assertEqual(session.accepted_count, 2)
        self.assertFalse(session.accepted_players.filter(pk=self.a.pk).exists())

    def test_treasury_task_cancel_returns_treasury_not_manager(self):
        self.close(self.buy())
        task = self.create_treasury_task()
        transition(task_id=task.pk, actor_id=self.a.pk, action="cancel")
        self.assertEqual(self.treasury(), 40000)
        self.assertFalse(Wallet.objects.filter(player=self.a).exists())

    def test_authorization_and_no_generic_market_reversal(self):
        order = self.buy()
        with self.assertRaises(EconomyError):
            close_order(actor_id=self.b.pk, order_id=order.pk, action="deliver")
        with self.assertRaises(EconomyError):
            burn_credits(actor_id=self.b.pk, burn_id=uuid.uuid4(), units=1, reason="test")
        with self.assertRaises(EconomyError):
            self.create_treasury_task(actor=self.b)
        txn = LedgerTransaction.objects.get(source_type="market_order", kind="transfer")
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=txn.pk, reason="bypass")
        with override_settings(COMMUNITY_MARKET_MANAGER_IDS=""):
            with self.assertRaises(EconomyError):
                self.close(order)

    def test_market_ui_permission_buy_and_private_orders(self):
        self.login(self.cb)
        r = self.client.get(reverse("community:market"))
        self.assertContains(r, "Club jersey")
        self.assertContains(r, " CB")
        self.assertNotContains(r, "Manage Market")
        self.assertEqual(self.client.get(reverse("community:market_manage")).status_code, 404)
        r = self.client.post(reverse("community:market_buy", args=[self.offer.pk]), {
            "order_id": uuid.uuid4(), "revision": self.offer.updated_at.isoformat()})
        self.assertRedirects(r, reverse("community:market_orders"))
        self.assertContains(self.client.get(reverse("community:market_orders")), "Club jersey")
        self.login(self.cc)
        self.assertNotContains(self.client.get(reverse("community:market_orders")), "Club jersey")
        self.login(self.ca)
        self.assertContains(self.client.get(reverse("community:market_manage")), "Club jersey")

    def test_standalone_wallet_private_and_read_only(self):
        url = reverse("community:wallet")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login(self.cb)
        self.buy()
        count = LedgerTransaction.objects.count()
        response = self.client.get(url)
        self.assertContains(response, "My Wallet")
        self.assertContains(response, "60 CB")
        for name in ("market", "discount_privileges", "tasks", "market_orders"):
            self.assertContains(response, reverse("community:" + name))
        self.assertContains(response, "cb-wallet-actions")
        self.assertContains(response, "cb-wallet-fold")
        self.assertContains(response, "-40 CB")
        self.assertEqual(LedgerTransaction.objects.count(), count)
        self.login(self.cc)
        self.assertNotContains(self.client.get(url), "-40 CB")
        self.assertEqual(LedgerTransaction.objects.count(), count)
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_market_operator_qr_only_and_no_treasury_access(self):
        from .market_redemption import issue_collection_token, redeem_collection
        from .market_services import can_confirm_delivery, is_manager
        order = self.buy()
        token = issue_collection_token(order)
        self.login(self.cc)
        desk = reverse("community:market_collection_desk")
        preview = reverse("community:market_collection_preview")
        confirm = reverse("community:market_collection_confirm")
        self.assertEqual(self.client.get(desk).status_code, 404)
        with override_settings(COMMUNITY_MARKET_OPERATOR_IDS=str(self.c.pk)):
            self.assertTrue(can_confirm_delivery(self.c.pk))
            self.assertFalse(is_manager(self.c.pk))
            self.assertContains(self.client.get(reverse("community:market")), desk)
            page = self.client.get(desk)
            self.assertContains(page, "Scan collection QR")
            self.assertNotContains(page, "Community Treasury")
            self.assertNotContains(page, "Club jersey")
            for name in ("market_manage", "offer_create", "manage_grants"):
                self.assertEqual(self.client.get(reverse("community:" + name)).status_code, 404)
            self.assertEqual(self.client.get(reverse("community:offer_edit",
                                                     args=[self.offer.pk])).status_code, 404)
            for action in ("deliver", "refund"):
                self.assertEqual(self.client.post(reverse("community:order_action",
                    args=[order.pk]), {"action": action, "reason": "Denied"}).status_code, 404)
                with self.assertRaises(EconomyError):
                    close_order(actor_id=self.c.pk, order_id=order.pk,
                                action=action, reason="Denied")
            self.assertEqual(self.client.post(reverse("community:treasury_burn"), {}).status_code, 404)
            with self.assertRaises(EconomyError):
                self.create_treasury_task(actor=self.c)
            with self.assertRaises(EconomyError):
                burn_credits(actor_id=self.c.pk, burn_id=uuid.uuid4(), units=1, reason="Denied")
            self.assertEqual(self.client.post(preview, {"token": token},
                                             content_type="application/json").status_code, 200)
            order.refresh_from_db()
            self.assertEqual(order.status, "pending")
            with override_settings(COMMUNITY_MARKET_OPERATOR_IDS=""):
                self.assertEqual(self.client.post(confirm, {"token": token}).status_code, 404)
            count = LedgerTransaction.objects.count()
            self.assertRedirects(self.client.post(confirm, {"token": token}), desk)
            order.refresh_from_db()
            self.assertEqual(order.status, "delivered")
            self.assertEqual(order.closed_by_id, self.c.pk)
            self.assertEqual(LedgerTransaction.objects.count(), count)
            with self.assertRaises(EconomyError):
                redeem_collection(actor_id=self.c.pk, token=token)

    def test_market_operator_cannot_confirm_own_collection(self):
        from .market_redemption import issue_collection_token, redeem_collection
        order = self.buy()
        token = issue_collection_token(order)
        self.login(self.cb)
        with override_settings(COMMUNITY_MARKET_OPERATOR_IDS=str(self.b.pk)):
            self.assertEqual(self.client.post(reverse("community:market_collection_preview"),
                             {"token": token}, content_type="application/json").status_code, 400)
            with self.assertRaises(EconomyError):
                redeem_collection(actor_id=self.b.pk, token=token)
            order.refresh_from_db()
            self.assertEqual(order.status, "pending")

    def test_collection_qr_owner_only_and_preview_without_mutation(self):
        from .market_redemption import issue_collection_token
        order = self.buy()
        qr = reverse("community:market_collection_qr", args=[order.pk])
        preview = reverse("community:market_collection_preview")
        self.assertEqual(self.client.get(qr).status_code, 404)
        self.login(self.cc)
        self.assertEqual(self.client.get(qr).status_code, 404)
        self.login(self.cb)
        response = self.client.get(qr)
        self.assertContains(response, "data:image/png;base64,")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertContains(self.client.get(reverse("community:market_orders")), qr)
        token = issue_collection_token(order)
        self.assertEqual(self.client.post(preview, {"token": token},
                                         content_type="application/json").status_code, 404)
        self.login(self.ca)
        response = self.client.post(preview, {"token": token}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["player_name"], self.b.name)
        self.assertIn("Club jersey", response.json()["team_name"])
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_collection_qr_confirm_once_no_ledger_change(self):
        from .market_redemption import issue_collection_token, redeem_collection
        order = self.buy()
        token = issue_collection_token(order)
        before = treasury_summary()
        count = LedgerTransaction.objects.count()
        url = reverse("community:market_collection_confirm")
        self.login(self.cb)
        self.assertEqual(self.client.post(url, {"token": token}).status_code, 404)
        self.login(self.ca)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url, {"token": token}),
                             reverse("community:market_manage"))
        order.refresh_from_db()
        self.assertEqual(order.status, "delivered")
        self.assertEqual(order.closed_by_id, self.a.pk)
        self.assertEqual(order.close_reason, "QR verified")
        first = order.closed_at
        with self.assertRaises(EconomyError):
            redeem_collection(actor_id=self.a.pk, token=token)
        order.refresh_from_db()
        self.assertEqual(order.closed_at, first)
        self.assertEqual(LedgerTransaction.objects.count(), count)
        after = treasury_summary()
        self.assertEqual(after["outstanding"], before["outstanding"])
        self.assertEqual(after["treasury"], before["treasury"])
        self.assertEqual(after["pending"], 0)
        self.assertEqual(after["available"], order.price_units)
        self.login(self.cb)
        self.assertEqual(self.client.get(reverse("community:market_collection_qr",
                                                 args=[order.pk])).status_code, 404)

    def test_collection_qr_invalid_expired_refunded_and_wrong_scope(self):
        from django.core import signing
        from pfc_core.qr_utils import generate_player_token
        from .market_redemption import (issue_collection_token, redeem_collection,
                                        QR_PREFIX, QR_SALT)
        order = self.buy()
        token = issue_collection_token(order)
        wrong_buyer = QR_PREFIX + signing.dumps(
            {"order": str(order.pk), "buyer": self.c.pk}, salt=QR_SALT)
        for invalid in (token + "x", wrong_buyer, generate_player_token(self.b.pk), "",
                        QR_PREFIX + signing.dumps([], salt=QR_SALT)):
            with self.assertRaises(EconomyError):
                redeem_collection(actor_id=self.a.pk, token=invalid)
        with patch("community.market_redemption.QR_MAX_AGE_SECONDS", -1):
            with self.assertRaises(EconomyError):
                redeem_collection(actor_id=self.a.pk, token=token)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.close(order, "refund")
        with self.assertRaises(EconomyError):
            redeem_collection(actor_id=self.a.pk, token=token)

    def test_collection_csrf_and_manual_reason(self):
        from .market_redemption import issue_collection_token
        order = self.buy()
        token = issue_collection_token(order)
        client = Client(enforce_csrf_checks=True)
        self.login(self.ca, client)
        for name in ("market_collection_preview", "market_collection_confirm"):
            self.assertEqual(client.post(reverse("community:" + name),
                                         {"token": token}).status_code, 403)
        self.login(self.ca)
        url = reverse("community:order_action", args=[order.pk])
        self.client.post(url, {"action": "deliver"})
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.client.post(url, {"action": "deliver", "reason": "No phone"})
        order.refresh_from_db()
        self.assertEqual(order.status, "delivered")
        self.assertEqual(order.close_reason, "Manual: No phone")

    def test_manager_create_and_edit_offer_stale_stock(self):
        self.login(self.ca)
        r = self.client.post(reverse("community:offer_create"), {
            "title": "Tournament fee", "category": "participation", "description": "One registration",
            "price": "25.5", "quantity": 3, "is_active": "on"})
        self.assertRedirects(r, reverse("community:market_manage"))
        offer = MarketOffer.objects.get(title="Tournament fee")
        self.assertEqual(offer.price_units, 25500)
        old_qty = self.offer.available_quantity
        self.buy()
        r = self.client.post(reverse("community:offer_edit", args=[self.offer.pk]), {
            "title": "Club jersey", "category": "product", "description": "Size M",
            "price": "40", "quantity": 2, "is_active": "on",
            "revision": self.offer.updated_at.isoformat(), "old_quantity": old_qty})
        self.assertContains(r, "Offer or stock changed")
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 1)

    def test_disabled_and_csrf(self):
        self.login(self.ca)
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            self.assertEqual(self.client.get(reverse("community:market")).status_code, 404)
            self.assertEqual(self.client.get(reverse("community:market_manage")).status_code, 404)
            with self.assertRaises(EconomyError):
                self.buy()
        client = Client(enforce_csrf_checks=True)
        self.login(self.cb, client)
        r = client.post(reverse("community:market_buy", args=[self.offer.pk]), {
            "order_id": uuid.uuid4(), "revision": self.offer.updated_at.isoformat()})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(MarketOrder.objects.exists())


class MarketConcurrencyTests(MarketFixture, TransactionTestCase):
    def setUp(self):
        self.setup_market()
        # TransactionTestCase flushes seeded data between tests. Each locking
        # test must establish its own effective policy independently of order.
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now() - timedelta(days=1),
            "initial_units": 100000,
        })

    def test_collection_concurrent_replay_only_one_succeeds(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL locking test")
        from .market_redemption import issue_collection_token, redeem_collection
        token = issue_collection_token(self.buy())
        barrier = Barrier(2)
        def run(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                redeem_collection(actor_id=self.a.pk, token=token)
                return "delivered"
            except EconomyError:
                return "rejected"
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(run, range(2)))
        self.assertCountEqual(result, ["delivered", "rejected"])
        self.assertEqual(MarketOrder.objects.get().status, "delivered")
        self.assertEqual(self.treasury(), 40000)

    def test_last_unit_only_one_buyer(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL locking test")
        self.offer.available_quantity = 1
        self.offer.save()
        barrier = Barrier(2)
        def run(pid):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                purchase(buyer_id=pid, order_id=uuid.uuid4(),
                         offer_id=self.offer.pk, revision=self.offer.updated_at)
                return "bought"
            except EconomyError as exc:
                if str(exc) != "Offer no longer available":
                    raise
                return "rejected"
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(run, [self.b.pk, self.c.pk]))
        self.assertCountEqual(result, ["bought", "rejected"])
        self.assertEqual(MarketOrder.objects.count(), 1)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 0)
        self.assertEqual(self.treasury(), 40000)


class ManualCreditGrantTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        config = override_settings(COMMUNITY_CREDIT_GRANT_ADMIN_IDS=str(self.a.pk))
        config.enable()
        self.addCleanup(config.disable)

    def grant(self, **kwargs):
        from .admin_grants import grant_credits
        data = dict(actor_id=self.a.pk, player_id=self.b.pk, grant_id=uuid.uuid4(),
                    units=5000, reason="Community contribution")
        data.update(kwargs)
        return grant_credits(**data)

    def test_transfer_replay_and_conflicting_replay(self):
        self.close(self.buy())
        outstanding = treasury_summary()["outstanding"]
        ref = uuid.uuid4()
        first = self.grant(grant_id=ref)
        self.assertEqual(self.grant(grant_id=ref).pk, first.pk)
        self.assertEqual(balance(self.b), 65000)
        self.assertEqual(treasury_summary()["outstanding"], outstanding)
        self.assertEqual(sum(first.entries.values_list("delta_units", flat=True)), 0)
        with self.assertRaises(EventConflict):
            self.grant(grant_id=ref, units=6000)

    def test_treasury_grant_respects_refund_liability(self):
        order = self.buy()
        with self.assertRaises(InsufficientFunds):
            self.grant()
        self.close(order)
        before = treasury_summary()["outstanding"]
        ref = uuid.uuid4()
        self.grant(grant_id=ref)
        self.grant(grant_id=ref)
        self.assertEqual(balance(self.b), 65000)
        self.assertEqual(self.treasury(), 35000)
        self.assertEqual(treasury_summary()["outstanding"], before)

    def test_requires_explicit_admin_permission(self):
        with override_settings(COMMUNITY_CREDIT_GRANT_ADMIN_IDS=""):
            with self.assertRaises(EconomyError):
                self.grant()
        with self.assertRaises(EconomyError):
            self.grant(actor_id=self.b.pk, player_id=self.c.pk)
        with self.assertRaises(EconomyError):
            self.grant(player_id=self.a.pk)

    def test_grant_ui_permissions_and_confirmed_post(self):
        url = reverse("community:manage_grants")
        session = self.client.session
        session["player_codename"] = self.cb
        session.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        session = self.client.session
        session["player_codename"] = self.ca
        session.save()
        self.assertContains(self.client.get(url, {"player": self.b.pk}), self.b.name)
        self.close(self.buy())
        data = dict(grant_id=uuid.uuid4(), player_id=self.b.pk, amount="1.5",
                    reason="Contribution", confirm="on")
        self.assertEqual(self.client.post(url, dict(data, source="issuer")).status_code, 200)
        self.assertEqual(balance(self.b), 60000)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertEqual(balance(self.b), 61500)
        self.assertEqual(self.treasury(), 38500)
        self.assertEqual(treasury_summary()["outstanding"], 100000)


class DiscountCatalogTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()

    def login(self, code):
        session = self.client.session
        session["player_codename"] = code
        session.save()

    def test_manager_euro_only_catalog_and_server_cb_guard(self):
        self.login(self.ca)
        response = self.client.post(reverse("community:offer_create"), {
            "title": "Euro only", "category": "product", "description": "At the store",
            "cb_purchase_enabled": "no", "euro_price": "10", "bronze_price": "8",
            "silver_price": "7", "gold_price": "6", "quantity": 3, "is_active": "on"})
        self.assertRedirects(response, reverse("community:market_manage"))
        offer = MarketOffer.objects.get(title="Euro only")
        self.assertFalse(offer.cb_purchase_enabled)
        self.assertIsNone(offer.price_units)
        self.assertEqual(offer.gold_price, 6)
        self.login(self.cb)
        page = self.client.get(reverse("community:market"))
        self.assertContains(page, "Euro only")
        self.assertContains(page, "Bronze")
        self.assertContains(page, "Silver")
        self.assertContains(page, "Gold")
        self.assertNotContains(page, reverse("community:market_buy", args=[offer.pk]))
        count = LedgerTransaction.objects.count()
        with self.assertRaises(EconomyError):
            purchase(buyer_id=self.b.pk, order_id=uuid.uuid4(), offer_id=offer.pk,
                     revision=offer.updated_at)
        from .collective_services import available
        offer.collective_enabled = True
        self.assertFalse(available(offer, offer.updated_at))
        self.assertEqual(LedgerTransaction.objects.count(), count)

    def test_disabled_offer_does_not_invalidate_existing_order(self):
        order = self.buy()
        self.offer.refresh_from_db()
        self.offer.cb_purchase_enabled = False
        self.offer.euro_price = 10
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.buy()
        self.close(order, "refund")
        self.assertEqual(balance(self.b), 100000)

    def test_invalid_prices_rejected_and_policy_versions_preserved(self):
        from .models import DiscountPolicy
        self.login(self.ca)
        url = reverse("community:offer_create")
        base = {"title": "Invalid discount", "category": "product", "description": "Test",
                "cb_purchase_enabled": "no", "euro_price": "10", "quantity": 2, "is_active": "on"}
        for values in ({"gold_price":"0"}, {"gold_price":"11"},
                       {"bronze_price":"6","gold_price":"8"}):
            self.assertEqual(self.client.post(url, dict(base, **values)).status_code, 200)
        self.assertFalse(MarketOffer.objects.filter(title="Invalid discount").exists())
        settings_url = reverse("community:discount_policies")
        data = {"tier":"gold", "cost":"20", "duration_days":"30", "max_uses":"5", "enabled":"on"}
        self.assertRedirects(self.client.post(settings_url, data), settings_url)
        prior = DiscountPolicy.objects.get()
        self.assertRedirects(self.client.post(settings_url, dict(data, cost="10", duration_days="7")), settings_url)
        prior.refresh_from_db()
        self.assertEqual(prior.cost_units, 20000)
        self.assertEqual(prior.duration_days, 30)
        self.assertEqual(DiscountPolicy.objects.filter(tier="gold").first().cost_units, 10000)
        self.assertEqual(DiscountPolicy.objects.count(), 2)
        self.login(self.cb)
        self.assertEqual(self.client.get(settings_url).status_code, 404)
        self.assertEqual(self.client.post(settings_url, data).status_code, 404)
        self.assertEqual(DiscountPolicy.objects.count(), 2)
        self.assertFalse(LedgerTransaction.objects.exists())
