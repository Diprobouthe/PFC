import uuid
from django.test import TestCase
from django.urls import reverse
from .models import Sponsor, LedgerTransaction, Wallet
from .partner_access import configure_access
from .services import EconomyError, EventConflict, InsufficientFunds, reverse_transaction
from .market_services import treasury_summary, close_order
from .treasury_services import contribute_player, contribute_sponsor
from .test_market import MarketFixture
from .tests import award, balance


class TreasuryTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()

    def login(self):
        session = self.client.session
        session["player_codename"] = self.cb
        session.save()

    def test_player_contribution_conserves_supply_and_is_idempotent(self):
        award(self.b)
        ref = uuid.uuid4()
        before = treasury_summary()["outstanding"]
        args = dict(player_id=self.b.pk, contribution_id=ref, units=5000)
        first = contribute_player(**args)
        self.assertEqual(first.pk, contribute_player(**args).pk)
        self.assertEqual(balance(self.b), 95000)
        self.assertEqual(treasury_summary()["available"], 5000)
        self.assertEqual(treasury_summary()["outstanding"], before)
        with self.assertRaises(EventConflict):
            contribute_player(**{**args, "units": 6000})
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=first.pk, reason="test")
        with self.assertRaises(InsufficientFunds):
            contribute_player(**{**args, "contribution_id": uuid.uuid4(), "units": 96000})

    def test_contribution_does_not_issue_initial_credits(self):
        with self.assertRaises(InsufficientFunds):
            contribute_player(player_id=self.b.pk, contribution_id=uuid.uuid4(), units=1)
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_member_page_and_post(self):
        award(self.b)
        url = reverse("community:treasury")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login()
        self.assertContains(self.client.get(url), "Community Treasury")
        wallet = self.client.get(reverse("community:wallet"))
        self.assertContains(wallet, "Community Treasury")
        self.assertContains(wallet, f'href="{url}"')
        self.assertContains(wallet, f'action="{reverse("community:treasury_contribute")}"')
        market = self.client.get(reverse("community:market"))
        self.assertContains(market, f'href="{reverse("community:wallet")}"')
        self.assertNotContains(market, "Community Treasury")
        post_url = reverse("community:treasury_contribute")
        self.assertEqual(self.client.get(post_url).status_code, 405)
        data = {"amount": "2.5", "contribution_id": uuid.uuid4()}
        self.client.post(post_url, data)
        self.client.post(post_url, data)
        self.assertEqual(balance(self.b), 97500)
        self.assertEqual(treasury_summary()["available"], 2500)

    def test_partner_contribution_only_to_treasury(self):
        sponsor = Sponsor.objects.create(name="Partner A")
        configure_access(sponsor, pin="82197463", owner_pin="13579246")
        access = sponsor.partner_access
        self.offer.sponsor = sponsor
        self.offer.sponsor_credit_units = 6000
        self.offer.save()
        order = self.buy()
        close_order(actor_id=self.a.pk, order_id=order.pk, action="deliver", reason="Handed over")
        before = treasury_summary()["outstanding"]
        url = reverse("community:partner", args=[access.link_id])
        data = {"action": "contribute", "amount": "2", "contribution_id": uuid.uuid4()}
        self.client.post(url, data)
        self.assertEqual(Wallet.objects.get(sponsor=sponsor).balance_units, 6000)
        self.client.post(url, {"action": "login", "pin": "82197463"})
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.client.post(url, {"action": "owner_login", "pin": "13579246"})
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(Wallet.objects.get(sponsor=sponsor).balance_units, 4000)
        self.assertEqual(treasury_summary()["available"], 42000)
        self.assertEqual(treasury_summary()["outstanding"], before)
        with self.assertRaises(InsufficientFunds):
            contribute_sponsor(access_id=access.pk, version=access.version,
                owner_version=access.owner_version, contribution_id=uuid.uuid4(), units=4001)
