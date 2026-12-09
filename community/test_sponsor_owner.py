import uuid
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from .models import Sponsor, SponsorGrant, Wallet, LedgerTransaction
from .partner_access import configure_access, OWNER_SESSION_KEY, MAX_FAILURES
from .market_services import close_order, treasury_summary
from .market_redemption import issue_collection_token
from .sponsor_services import grant_player
from .services import EconomyError, EventConflict, InsufficientFunds, reverse_transaction
from .tests import balance
from .test_market import MarketFixture


class SponsorOwnerTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.sponsor = Sponsor.objects.create(name="Partner A")
        configure_access(self.sponsor, pin="82197463", owner_pin="13579246")
        self.access = self.sponsor.partner_access
        self.offer.sponsor = self.sponsor
        self.offer.sponsor_credit_units = 10000
        self.offer.save()
        self.order = self.buy()
        close_order(actor_id=self.a.pk, order_id=self.order.pk, action="deliver", reason="Handed over")
        self.url = reverse("community:partner", args=[self.access.link_id])

    def enable(self):
        configure_access(self.sponsor, player_sponsorship_enabled=True)
        self.access.refresh_from_db()

    def login(self):
        self.client.post(self.url, {"action": "login", "pin": "82197463"})

    def owner(self):
        self.login()
        return self.client.post(self.url, {"action": "owner_login", "pin": "13579246"})

    def sponsor_balance(self):
        return Wallet.objects.get(sponsor=self.sponsor).balance_units

    def grant(self, **changes):
        args = dict(access_id=self.access.pk, version=self.access.version,
                    owner_version=self.access.owner_version, grant_id=uuid.uuid4(),
                    player_id=self.b.pk, units=3000)
        return grant_player(**{**args, **changes})

    def test_staff_cannot_read_or_spend_owner_wallet(self):
        self.enable()
        self.login()
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")
        self.assertNotContains(self.client.get(self.url+"?q=Player"), "grantPlayer")
        self.assertEqual(self.client.post(self.url, {"action": "contribute", "amount":"1",
            "contribution_id":uuid.uuid4()}).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"action":"sponsor_player", "amount":"1",
            "player_id":self.b.pk, "grant_id":uuid.uuid4(), "confirm":"on"}).status_code, 403)
        self.assertEqual(self.sponsor_balance(), 10000)
        self.assertContains(self.client.get(self.url), "Scan collection QR")

    def test_owner_scope_and_logout(self):
        self.owner()
        page = self.client.get(self.url)
        self.assertContains(page, "partnerWalletBalance")
        self.assertNotContains(page, "grantPlayer")
        self.assertNotContains(page, 'id="qrScanModal"')
        self.client.post(self.url, {"action":"owner_logout"})
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")
        self.assertContains(self.client.get(self.url), "Scan collection QR")

    def test_owner_pin_rotation_and_expiry_do_not_break_staff(self):
        self.owner()
        configure_access(self.sponsor, owner_pin="24681357")
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")
        self.assertContains(self.client.get(self.url), "Scan collection QR")
        self.client.post(self.url, {"action":"owner_login", "pin":"24681357"})
        self.assertContains(self.client.get(self.url), "partnerWalletBalance")
        session = self.client.session
        data = session[OWNER_SESSION_KEY]
        data["expires"] = (timezone.now()-timedelta(seconds=1)).timestamp()
        session[OWNER_SESSION_KEY] = data
        session.save()
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")

    def test_owner_lockout_independent(self):
        self.login()
        for _ in range(MAX_FAILURES):
            self.client.post(self.url, {"action":"owner_login", "pin":"00000000"})
        self.client.post(self.url, {"action":"owner_login", "pin":"13579246"})
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")
        self.assertContains(self.client.get(self.url), "Scan collection QR")

    def test_grant_off_by_default_no_supply_change_and_exact_replay(self):
        with self.assertRaises(EconomyError):
            self.grant()
        self.enable()
        before = treasury_summary()["outstanding"]
        ref = uuid.uuid4()
        first = self.grant(grant_id=ref)
        self.assertEqual(first.pk, self.grant(grant_id=ref).pk)
        self.assertEqual(self.sponsor_balance(), 7000)
        self.assertEqual(balance(self.b), 63000)
        self.assertEqual(treasury_summary()["outstanding"], before)
        self.assertEqual(first.purpose, "general")
        with self.assertRaises(EventConflict):
            self.grant(grant_id=ref, units=3001)
        with self.assertRaises(InsufficientFunds):
            self.grant(units=7001)
        self.assertEqual(SponsorGrant.objects.count(), 1)
        txn = LedgerTransaction.objects.get(event_key=f"sponsor:grant:{ref}")
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=txn.pk, reason="not allowed")

    def test_confirmed_web_grant_and_impact_privacy(self):
        self.enable()
        self.owner()
        self.assertContains(self.client.get(self.url+"?q=Player"), "grantPlayer")
        data = {"action":"sponsor_player","amount":"3","player_id":self.b.pk,"grant_id":uuid.uuid4()}
        self.client.post(self.url, data)
        self.assertFalse(SponsorGrant.objects.exists())
        self.client.post(self.url, {**data,"confirm":"on"})
        self.assertEqual(self.sponsor_balance(), 7000)
        self.assertEqual(SponsorGrant.objects.count(), 1)
        page = self.client.get(self.url)
        self.assertEqual(page.context["sponsored"], 3)
        self.assertEqual(page.context["impact_rows"][0]["total"], 3)
        self.assertNotIn("balance", page.context["impact_rows"][0])
        self.assertNotIn("player", page.context["impact_rows"][0])

    def test_admin_distinct_pins_and_explicit_enable(self):
        root = get_user_model().objects.create_superuser(username="owner-root", password="test-pass")
        admin = Client()
        admin.force_login(root)
        url = reverse("admin:community_sponsor_change", args=[self.sponsor.pk])
        data = {"name":self.sponsor.name,"is_active":"on"}
        self.assertEqual(admin.post(url, {**data,"owner_pin":"82197463"}).status_code, 200)
        self.assertEqual(admin.post(url, {**data,"owner_pin":"86421357","player_sponsorship_enabled":"on"}).status_code, 302)
        self.access.refresh_from_db()
        self.assertTrue(check_password("86421357", self.access.owner_pin_hash))
        self.assertTrue(self.access.player_sponsorship_enabled)
        self.assertNotContains(admin.get(url), "86421357")

    def test_owner_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(self.url, {"action":"owner_login","pin":"13579246"}).status_code, 403)
        self.assertEqual(client.post(self.url, {"action":"sponsor_player"}).status_code, 403)

    def test_owner_revocation_disables_grants_without_breaking_staff(self):
        self.enable()
        self.owner()
        configure_access(self.sponsor, revoke_owner=True)
        self.access.refresh_from_db()
        self.assertFalse(self.access.player_sponsorship_enabled)
        self.assertNotContains(self.client.get(self.url), "partnerWalletBalance")
        self.assertContains(self.client.get(self.url), "Scan collection QR")
        configure_access(self.sponsor, owner_pin="86421357")
        self.access.refresh_from_db()
        self.assertFalse(self.access.player_sponsorship_enabled)
        with self.assertRaises(EconomyError):
            self.grant()

    def test_player_grant_cannot_be_forged_without_source(self):
        from .services import _post, sponsor_wallet, player_wallet
        self.enable()
        with self.assertRaises(EconomyError):
            _post(event_key=f"sponsor:grant:{uuid.uuid4()}", kind="transfer",
                  reason="sponsor_player_grant", source_type="sponsor_grant",
                  source_id=uuid.uuid4(), changes=[
                      (sponsor_wallet(self.sponsor.pk), -1000),
                      (player_wallet(self.b.pk), 1000)])
        self.assertEqual(self.sponsor_balance(), 10000)
