import json
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from .models import Sponsor, SponsorAccess, MarketOrder, LedgerTransaction
from .partner_access import configure_access, SESSION_KEY, MAX_FAILURES
from .market_redemption import issue_collection_token
from .market_services import treasury_summary
from .test_market import MarketFixture


class PartnerTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.sponsor = Sponsor.objects.create(name="Partner A")
        self.other = Sponsor.objects.create(name="Partner B")
        configure_access(self.sponsor, pin="82197463")
        configure_access(self.other, pin="93728146")
        self.access = self.sponsor.partner_access
        self.other_access = self.other.partner_access
        self.offer.sponsor = self.sponsor
        self.offer.save()
        self.order = self.buy()
        self.token = issue_collection_token(self.order)

    def url(self, name="partner", access=None):
        return reverse("community:" + name, args=[(access or self.access).link_id])

    def login_partner(self, client=None, access=None, pin="82197463"):
        client = client or self.client
        return client.post(self.url(access=access), {"action": "login", "pin": pin})

    def preview(self, token=None, client=None, access=None):
        return (client or self.client).post(self.url("partner_preview", access),
            json.dumps({"token": token or self.token}), content_type="application/json")

    def confirm(self, token=None, client=None, access=None):
        return (client or self.client).post(self.url("partner_confirm", access),
            {"token": token or self.token})

    def test_scoped_login_and_single_delivery_without_ledger_change(self):
        self.assertNotContains(self.client.get(self.url()), 'id="qrScanModal"')
        self.assertEqual(self.preview().status_code, 403)
        self.confirm()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")
        self.assertEqual(self.login_partner().status_code, 302)
        page = self.client.get(self.url())
        self.assertContains(page, 'id="qrScanModal"')
        from django.utils.html import escapejs
        self.assertContains(page, 'window.QR_RESOLVE_URL = "' +
                            str(escapejs(self.url("partner_preview"))) + '";')
        self.assertContains(page, self.url("partner_confirm"))
        self.assertNotContains(page, "Community Treasury")
        self.assertEqual(self.preview().json()["player_name"], self.order.title_snapshot)
        self.assertNotIn(self.order.buyer.name, str(self.preview().json()))
        self.assertEqual(self.preview(access=self.other_access).status_code, 403)
        self.assertEqual(self.client.get(reverse("community:market_manage")).status_code, 404)
        self.assertEqual(self.client.get(reverse("community:wallet")).status_code, 404)
        before = treasury_summary()
        count = LedgerTransaction.objects.count()
        self.confirm()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "delivered")
        self.assertEqual(self.order.closed_by_sponsor, self.sponsor)
        self.assertIsNone(self.order.closed_by)
        self.assertEqual(treasury_summary()["pending"], 0)
        self.assertEqual(treasury_summary()["outstanding"], before["outstanding"])
        self.assertEqual(LedgerTransaction.objects.count(), count)
        self.assertEqual(self.preview().status_code, 400)
        self.confirm()
        self.assertEqual(LedgerTransaction.objects.count(), count)

    def test_wrong_sponsor_and_unlinked_orders_cannot_be_redeemed(self):
        self.login_partner(access=self.other_access, pin="93728146")
        self.assertEqual(self.preview(access=self.other_access).status_code, 400)
        self.confirm(access=self.other_access)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")
        self.offer.sponsor = None
        self.offer.save()
        ordinary = self.buy(player=self.c)
        self.login_partner()
        self.assertEqual(self.preview(issue_collection_token(ordinary)).status_code, 400)
        self.confirm(issue_collection_token(ordinary))
        ordinary.refresh_from_db()
        self.assertEqual(ordinary.status, "pending")
        self.assertEqual(self.order.sponsor_id, self.sponsor.pk)

    def test_pin_rotation_revocation_expiry_and_lockout(self):
        self.assertTrue(check_password("82197463", self.access.pin_hash))
        for _ in range(MAX_FAILURES):
            self.assertEqual(self.login_partner(pin="00000000").status_code, 200)
        self.assertEqual(self.login_partner().status_code, 200)
        self.access.refresh_from_db()
        self.assertGreater(self.access.locked_until, timezone.now())
        configure_access(self.sponsor, pin="28476139")
        self.access.refresh_from_db()
        self.assertEqual(self.login_partner(pin="28476139").status_code, 302)
        self.assertEqual(self.preview().status_code, 200)
        configure_access(self.sponsor, pin="12345678")
        self.assertEqual(self.preview().status_code, 403)
        self.assertEqual(self.login_partner(pin="12345678").status_code, 302)
        session = self.client.session
        data = session[SESSION_KEY]
        data["expires"] = (timezone.now()-timedelta(seconds=1)).timestamp()
        session[SESSION_KEY] = data
        session.save()
        self.assertEqual(self.preview().status_code, 403)
        self.login_partner(pin="12345678")
        configure_access(self.sponsor, revoke=True)
        self.assertEqual(self.preview().status_code, 403)

    def test_inactive_sponsor_and_forged_qr(self):
        self.login_partner()
        self.assertEqual(self.preview(self.token+"invalid").status_code, 400)
        self.sponsor.is_active = False
        self.sponsor.save()
        self.assertEqual(self.preview().status_code, 404)
        self.confirm()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")
        from .services import EconomyError
        with self.assertRaises(EconomyError):
            self.buy(player=self.c)
        self.close(self.order, "refund")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "refunded")

    def test_admin_can_set_pin_without_player_account_and_revoke(self):
        root = get_user_model().objects.create_superuser(
            username="partner-root", email="root@example.test", password="test-pass")
        admin = Client()
        admin.force_login(root)
        url = reverse("admin:community_sponsor_change", args=[self.sponsor.pk])
        response = admin.post(url, {"name": self.sponsor.name, "is_active": "on",
            "partner_pin": "71638194"})
        self.assertEqual(response.status_code, 302)
        self.access.refresh_from_db()
        self.assertTrue(check_password("71638194", self.access.pin_hash))
        self.assertContains(admin.get(url), self.url())
        self.assertNotContains(admin.get(url), "71638194")
        self.login_partner(pin="71638194")
        response = admin.post(url, {"name": self.sponsor.name, "is_active": "on",
            "revoke_partner_access": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.preview().status_code, 403)

    def test_partner_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.login_partner(client=client).status_code, 403)
        self.assertEqual(self.confirm(client=client).status_code, 403)


    def test_manager_offer_editor_binds_sponsor_and_cannot_reassign_purchased_offer(self):
        session = self.client.session
        session["player_codename"] = self.ca
        session.save()
        create = reverse("community:offer_create")
        response = self.client.post(create, {"title": "Partner gift", "category": "product",
            "description": "One unit", "price": "15", "quantity": "10", "is_active": "on",
            "sponsor": self.other.pk})
        self.assertEqual(response.status_code, 302)
        from .models import MarketOffer
        offer = MarketOffer.objects.get(title="Partner gift")
        self.assertEqual(offer.sponsor_id, self.other.pk)
        self.offer.refresh_from_db()
        edit = reverse("community:offer_edit", args=[self.offer.pk])
        response = self.client.post(edit, {
            "title": self.offer.title, "description": self.offer.description,
            "category": self.offer.category, "price": "40",
            "quantity": self.offer.available_quantity, "is_active": "on",
            "revision": self.offer.updated_at.isoformat(),
            "old_quantity": self.offer.available_quantity, "sponsor": self.other.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.sponsor_id, self.sponsor.pk)
        self.order.refresh_from_db()
        self.assertEqual(self.order.sponsor_id, self.sponsor.pk)


    def test_partner_browser_csrf_same_origin_login(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get(self.url(), secure=True)
        self.assertEqual(page["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertContains(page, 'name="referrer" content="strict-origin-when-cross-origin"')
        token = client.cookies["csrftoken"].value
        response = client.post(self.url(), {"action": "login", "pin": "82197463",
            "csrfmiddlewaretoken": token}, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.post(self.url("partner_preview"), json.dumps({"token": self.token}),
            content_type="application/json", secure=True, HTTP_ORIGIN="https://testserver",
            HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(client.post(self.url(), {"action": "login", "pin": "82197463",
            "csrfmiddlewaretoken": token}, secure=True, HTTP_ORIGIN="null").status_code, 403)
