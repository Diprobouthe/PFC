from datetime import timedelta
from django.test import Client, TestCase, TransactionTestCase
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections, connection
from django.urls import reverse
from django.utils import timezone
from . import discount_redemption as qr, representative_services as reps
from .models import RepresentativeInvitation, DiscountQR, LedgerTransaction, RewardPolicy
from .partner_access import configure_access
from .services import EconomyError
from .test_remote_discount import RemoteFixture


class RepresentativeTests(RemoteFixture, TestCase):
    def setUp(self):
        self.setup_remote()
        self.sponsor = self.sponsors[0]
        configure_access(self.sponsor, owner_pin="13579246")
        self.access = self.sponsor.partner_access
        self.access.refresh_from_db()
        self.url = reverse("community:partner", args=[self.access.link_id])
        self.owner = Client()
        self.staff_login(self.owner)

    def action(self, action, player=None):
        data = {"action": "representative_" + action}
        if player:
            data["player_id"] = player.pk
        return self.owner.post(self.url, data)

    def login_owner(self):
        self.assertEqual(self.owner.post(self.url, {"action":"owner_login", "pin":"13579246"}).status_code, 302)

    def invite(self, player):
        self.assertEqual(self.action("invite", player).status_code, 302)
        return RepresentativeInvitation.objects.get(sponsor=self.sponsor, status="pending")

    def test_staff_cannot_manage_and_owner_search_is_scoped(self):
        self.assertNotContains(self.owner.get(self.url), "manageRepresentative")
        for action in ("invite", "revoke", "cancel"):
            self.assertEqual(self.action(action, self.c).status_code, 403)
        self.login_owner()
        self.assertContains(self.owner.get(self.url), "manageRepresentative")
        response = self.owner.get(self.url, {"rep_q": self.c.name})
        self.assertContains(response, "representativePlayer")
        other = self.sponsors[1]
        url = reverse("community:partner", args=[other.partner_access.link_id])
        self.assertEqual(self.owner.post(url, {"action":"representative_invite", "player_id":self.c.pk}).status_code, 403)

    def test_consent_replacement_and_coupon_release(self):
        self.login_owner()
        old_request = self.create()
        invitation = self.invite(self.c)
        self.assertEqual(self.invite(self.c).pk, invitation.pk)
        self.sponsor.refresh_from_db()
        self.assertEqual(self.sponsor.messaging_representative_id, self.a.pk)
        url = reverse("community:representative_respond", args=[invitation.pk])
        self.player_login(self.client, self.cb)
        self.assertNotIn("representative_requests", self.client.get(reverse("invites:inbox")).json())
        self.assertEqual(self.client.post(url, {"action":"accept"}).status_code, 400)
        self.player_login(self.client, self.cc)
        self.assertEqual(self.client.get(reverse("invites:inbox")).json()["representative_requests"][0]["url"], url)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {"action":"accept"}).status_code, 200)
        self.sponsor.refresh_from_db()
        self.assertEqual(self.sponsor.messaging_representative_id, self.c.pk)
        old_request.refresh_from_db()
        self.assertEqual(old_request.status, "cancelled")
        self.assertEqual(qr.remaining(self.privilege)[0], 3)
        new_request = self.create()
        self.assertEqual(new_request.invitation.recipient_id, self.c.pk)
        with self.assertRaises(EconomyError):
            self.respond(old_request)
        self.respond(new_request, actor=self.c)
        self.assertEqual(qr.remaining(self.privilege)[0], 2)
        self.assertEqual(self.action("revoke").status_code, 302)
        self.sponsor.refresh_from_db()
        self.assertIsNone(self.sponsor.messaging_representative_id)
        self.assertEqual(self.client.post(url, {"action":"accept"}).status_code, 400)
        new_request.refresh_from_db()
        self.assertEqual(new_request.status, "accepted")
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(), 1)

    def test_decline_cancel_expiry_and_credential_rotation(self):
        self.login_owner()
        grant = self.invite(self.c)
        reps.respond(invitation_id=grant.pk, player_id=self.c.pk, action="decline")
        self.sponsor.refresh_from_db()
        self.assertEqual(self.sponsor.messaging_representative_id, self.a.pk)
        grant = self.invite(self.c)
        self.action("cancel")
        with self.assertRaises(EconomyError):
            reps.respond(invitation_id=grant.pk, player_id=self.c.pk, action="accept")
        grant = self.invite(self.c)
        RepresentativeInvitation.objects.filter(pk=grant.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        with self.assertRaises(EconomyError):
            reps.respond(invitation_id=grant.pk, player_id=self.c.pk, action="accept")
        grant = self.invite(self.c)
        configure_access(self.sponsor, owner_pin="24681357")
        with self.assertRaises(EconomyError):
            reps.respond(invitation_id=grant.pk, player_id=self.c.pk, action="accept")
        self.assertEqual(self.action("revoke").status_code, 403)

    def test_revoke_releases_outstanding_coupon_without_charge(self):
        self.login_owner()
        item = self.create()
        ledger = LedgerTransaction.objects.count()
        self.action("revoke")
        item.refresh_from_db()
        self.assertEqual(item.status, "cancelled")
        self.assertEqual(qr.remaining(self.privilege)[0], 3)
        self.assertEqual(LedgerTransaction.objects.count(), ledger)
        self.issue()

    def test_response_requires_csrf(self):
        self.login_owner()
        grant = self.invite(self.c)
        client = Client(enforce_csrf_checks=True)
        self.player_login(client, self.cc)
        url = reverse("community:representative_respond", args=[grant.pk])
        self.assertEqual(client.post(url, {"action":"accept"}).status_code, 403)


class RepresentativeRaceTests(RemoteFixture, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now()-timedelta(days=1)})
        self.setup_remote(total=1)
        configure_access(self.sponsors[0], owner_pin="13579246")
        self.access = self.sponsors[0].partner_access
        self.access.refresh_from_db()

    def test_owner_revoke_races_coupon_accept(self):
        item = self.create()
        barrier = Barrier(2)

        def run(action):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if action == "revoke":
                    reps.owner_action(access_id=self.access.pk, version=self.access.version,
                        owner_version=self.access.owner_version, action="revoke")
                    return "revoked"
                return self.respond(item).status
            except EconomyError:
                return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            revoke = pool.submit(run, "revoke")
            accept = pool.submit(run, "accept")
            self.assertEqual(revoke.result(timeout=30), "revoked")
            outcome = accept.result(timeout=30)
        item.refresh_from_db()
        self.assertIn(item.status, ("accepted", "cancelled"))
        self.assertEqual(outcome, "accepted" if item.status == "accepted" else "rejected")
        self.assertEqual(DiscountQR.objects.filter(redeemed_at__isnull=False).count(),
                         int(item.status == "accepted"))
        self.sponsors[0].refresh_from_db()
        self.assertIsNone(self.sponsors[0].messaging_representative_id)
