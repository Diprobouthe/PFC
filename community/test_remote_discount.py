import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from . import discount_redemption as qr, remote_discount as remote
from .models import BusinessCategory, DiscountQR, LedgerTransaction, RemoteDiscountRequest, RewardPolicy
from .partner_access import configure_access
from .discount_services import issue_pass
from .services import EconomyError
from .test_discount_redemption import RedemptionFixture


class RemoteFixture(RedemptionFixture):
    def setup_remote(self, total=3):
        self.setup_redemption(total=total)
        self.offer.reservation_required = True
        self.offer.save()
        self.sponsors[0].messaging_representative = self.a
        self.sponsors[0].save()

    def create(self, **kwargs):
        params = dict(player_id=self.b.pk, pass_id=self.privilege.pk, offer_id=self.offer.pk,
                      request_id=uuid.uuid4(), terms="Room on agreed dates", expected_price=Decimal("6"))
        params.update(kwargs)
        return remote.create_request(**params)

    def respond(self, item, action="accept", actor=None):
        return remote.respond(request_id=item.pk, actor_id=(actor or self.a).pk, action=action)


class RemoteDiscountTests(RemoteFixture, TestCase):
    def setUp(self):
        self.setup_remote()

    def test_create_reserves_and_accept_is_idempotent(self):
        token = self.issue()
        confirmation = self.preview(token, 1)[3]
        count = LedgerTransaction.objects.count()
        pk = uuid.uuid4()
        item = self.create(request_id=pk)
        self.assertEqual(self.create(request_id=pk).pk, item.pk)
        self.assertEqual(item.invitation.recipient_id, self.a.pk)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)
        with self.assertRaises(EconomyError):
            self.issue()
        with self.assertRaises(EconomyError):
            self.redeem(confirmation, 1)
        with self.assertRaises(EconomyError):
            self.create()
        accepted = self.respond(item)
        self.assertEqual(self.respond(item).redemption_id, accepted.redemption_id)
        self.assertEqual(qr.remaining(self.privilege, self.sponsors[0].pk), (2, 1))
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 1)
        self.assertEqual(LedgerTransaction.objects.count(), count)
        with self.assertRaises(EconomyError):
            self.respond(item, "cancel", self.b)

    def test_cancel_decline_expiry_release(self):
        item = self.create()
        self.respond(item, "cancel", self.b)
        self.issue()
        item = self.create()
        self.respond(item, "decline")
        self.issue()
        item = self.create()
        RemoteDiscountRequest.objects.filter(pk=item.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        with self.assertRaises(EconomyError):
            self.respond(item)
        self.issue()
        self.create()
        item.refresh_from_db()
        self.assertEqual(item.status, "expired")
        self.assertEqual(qr.remaining(self.privilege)[0], 3)

    def test_authorization_and_revalidation(self):
        item = self.create()
        for actor in (self.b, self.c):
            with self.assertRaises(EconomyError):
                self.respond(item, actor=actor)
        self.offer.gold_price = 7
        self.offer.save()
        with self.assertRaises(EconomyError):
            self.respond(item)
        self.offer.gold_price = 6
        self.offer.save()
        self.sponsors[0].messaging_representative = self.c
        self.sponsors[0].save()
        for actor in (self.a, self.c):
            with self.assertRaises(EconomyError):
                self.respond(item, actor=actor)
        self.respond(item, "cancel", self.b)
        next_item = self.create()
        configure_access(self.sponsors[0], revoke=True)
        with self.assertRaises(EconomyError):
            self.respond(next_item, actor=self.c)

    def test_direct_qr_cannot_redeem_reservation_only_offer(self):
        token = self.issue()
        with self.assertRaises(EconomyError):
            self.preview(token)
        self.redeem(self.preview(token, 1)[3], 1)

    def test_message_link_and_private_detail(self):
        item = self.create()
        self.player_login(self.client, self.ca)
        response = self.client.post(reverse("invites:conversation", args=[self.b.pk]))
        self.assertEqual(response.json()["messages"][0]["coupon_request"]["status"], "pending")
        item.refresh_from_db()
        self.assertEqual(item.status, "pending")
        url = reverse("community:remote_discount_detail", args=[item.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.player_login(self.client, self.cb)
        hub = self.client.get(reverse("invites:hub"), {"peer": self.a.pk, "reservation": self.offer.pk})
        self.assertEqual(hub.context["initial_peer"], self.a)
        self.assertEqual(hub.context["reservation_offer"], self.offer)
        self.player_login(self.client, self.cc)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"action": "accept"}).status_code, 404)

    def test_explicit_pass_selection_and_independent_reservations(self):
        other = issue_pass(player_id=self.b.pk, pass_id=uuid.uuid4(), policy_id=self.policy.pk)
        self.player_login(self.client, self.cb)
        url = reverse("community:remote_discount_start", args=[self.offer.pk])
        page = self.client.get(url)
        self.assertEqual({row["pass"].pk for row in page.context["choices"]},
                         {self.privilege.pk, other.pk})
        self.assertIsNone(page.context["selected"])
        page = self.client.get(url, {"pass_id": other.pk})
        self.assertEqual(page.context["selected"]["pass"].pk, other.pk)
        data = {"request_id": uuid.uuid4(), "pass_id": other.pk,
                "terms": "Agreed dates", "expected_price": "6.00"}
        csrf_client = Client(enforce_csrf_checks=True)
        self.player_login(csrf_client, self.cb)
        self.assertEqual(csrf_client.post(url, data).status_code, 403)
        self.client.post(url, {k: v for k, v in data.items() if k != "pass_id"})
        self.assertFalse(RemoteDiscountRequest.objects.exists())
        response = self.client.post(url, data)
        item = RemoteDiscountRequest.objects.get()
        self.assertEqual(item.privilege_id, other.pk)
        self.assertRedirects(response, reverse("community:remote_discount_detail", args=[item.pk]))
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(RemoteDiscountRequest.objects.count(), 1)
        self.client.post(url, dict(data, pass_id=self.privilege.pk))
        self.assertEqual(RemoteDiscountRequest.objects.count(), 1)
        self.player_login(self.client, self.cc)
        self.client.post(url, dict(data, request_id=uuid.uuid4()))
        self.assertEqual(RemoteDiscountRequest.objects.count(), 1)
        self.issue()
        self.respond(item)
        self.assertEqual(qr.remaining(other)[0], 2)
        self.assertEqual(qr.remaining(self.privilege)[0], 3)

    def test_multiple_business_categories_filter_market(self):
        for key in ("accommodation", "transport"):
            category, _ = BusinessCategory.objects.get_or_create(key=key)
            self.sponsors[0].categories.add(category)
        self.player_login(self.client, self.cb)
        url = reverse("community:market")
        for key in ("accommodation", "transport"):
            response = self.client.get(url, {"business_category": key})
            self.assertEqual([row["offer"].pk for row in response.context["rows"]], [self.offer.pk])
            self.assertContains(response, "cb-category-grid")
            self.assertContains(response, "fa-bed")
            self.assertContains(response, "fa-bus")
        self.assertFalse(self.client.get(url, {"business_category": "sports"}).context["rows"])


class RemoteRaceTests(RemoteFixture, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        # TransactionTestCase flushes data-migration seed rows between tests.
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now() - timedelta(days=1)})
        self.setup_remote(total=1)

    def test_concurrent_accept_and_cancel(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        item = self.create()
        barrier = Barrier(2)

        def run(action, actor):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return self.respond(item, action, actor).status
            except EconomyError:
                return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            accept = pool.submit(run, "accept", self.a)
            cancel = pool.submit(run, "cancel", self.b)
            outcomes = {accept.result(timeout=30), cancel.result(timeout=30)}
        item.refresh_from_db()
        self.assertIn(item.status, ("accepted", "cancelled"))
        self.assertEqual(outcomes, {item.status, "rejected"})
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), int(item.status == "accepted"))

    def test_concurrent_qr_and_reservation_cannot_both_use_last_right(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        token = self.issue()
        confirmation = self.preview(token, 1)[3]
        barrier = Barrier(2)

        def run(action):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if action == "qr":
                    self.redeem(confirmation, 1)
                else:
                    self.create()
                return action
            except EconomyError:
                return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(run, "qr")
            two = pool.submit(run, "reservation")
            outcomes = {one.result(timeout=30), two.result(timeout=30)}
        self.assertIn("rejected", outcomes)
        self.assertEqual(len(outcomes), 2)
        if "reservation" in outcomes:
            self.respond(RemoteDiscountRequest.objects.get(status="pending"))
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 1)
