import uuid
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from .models import LedgerTransaction, MarketOffer, MarketOrder, Sponsor
from .services import EconomyError, sponsor_wallet, issuer_wallet, _post, reverse_transaction
from .market_services import close_order, treasury_summary
from .market_redemption import issue_collection_token, redeem_partner_collection, redeem_collection
from .partner_access import configure_access
from .test_market import MarketFixture


class SponsorCreditTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.sponsor = Sponsor.objects.create(name="Partner A")
        configure_access(self.sponsor, pin="82197463", owner_pin="13579246")
        self.access = self.sponsor.partner_access
        self.wallet = sponsor_wallet(self.sponsor.pk)
        self.offer.sponsor = self.sponsor
        self.offer.sponsor_credit_units = 10000
        self.offer.save()

    def sponsor_balance(self):
        self.wallet.refresh_from_db()
        return self.wallet.balance_units

    def redeem(self, order):
        return redeem_partner_collection(access_id=self.access.pk, version=self.access.version,
                                         token=issue_collection_token(order))

    def test_delivery_only_and_frozen_amount_per_purchase(self):
        first = self.buy()
        self.assertEqual(self.sponsor_balance(), 0)
        self.assertEqual(first.sponsor_credit_units, 10000)
        self.offer.refresh_from_db()
        self.offer.sponsor_credit_units = 7000
        self.offer.save()
        second = self.buy(player=self.c)
        before = treasury_summary()
        self.assertEqual(second.sponsor_credit_units, 7000)
        self.redeem(first)
        self.assertEqual(self.sponsor_balance(), 10000)
        first.refresh_from_db()
        self.assertEqual(first.status, "delivered")
        self.assertEqual(first.closed_by_sponsor_id, self.sponsor.pk)
        after = treasury_summary()
        self.assertEqual(after["treasury"], before["treasury"])
        self.assertEqual(after["outstanding"], before["outstanding"] + 10000)
        self.assertEqual(after["pending"], before["pending"] - first.price_units)
        txn = LedgerTransaction.objects.get(event_key=f"market:{first.pk}:sponsor_credit")
        self.assertEqual(txn.kind, "mint")
        self.assertEqual(sorted(txn.entries.values_list("delta_units", flat=True)), [-10000, 10000])
        self.assertEqual(txn.source_id, str(first.pk))
        # Manager retry of a closed order cannot mint a second time.
        close_order(actor_id=self.a.pk, order_id=first.pk, action="deliver")
        self.assertEqual(self.sponsor_balance(), 10000)
        self.redeem(second)
        self.assertEqual(self.sponsor_balance(), 17000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="sponsor_delivery").count(), 2)
        totals = treasury_summary()
        self.assertEqual(totals["outstanding"], totals["players"] + totals["sponsors"] +
                         totals["treasury"] + totals["escrow"])

    def test_refund_and_zero_rate_do_not_mint(self):
        order = self.buy()
        self.close(order, "refund")
        self.assertEqual(self.sponsor_balance(), 0)
        self.offer.refresh_from_db()
        self.offer.sponsor_credit_units = 0
        self.offer.save()
        older = self.buy(player=self.c)
        self.offer.refresh_from_db()
        self.offer.sponsor_credit_units = 10000
        self.offer.save()
        self.redeem(older)
        self.assertEqual(self.sponsor_balance(), 0)
        self.assertFalse(LedgerTransaction.objects.filter(reason="sponsor_delivery").exists())

    def test_partner_qr_replay_and_manager_qr(self):
        order = self.buy()
        token = issue_collection_token(order)
        redeem_partner_collection(access_id=self.access.pk, version=self.access.version, token=token)
        with self.assertRaises(EconomyError):
            redeem_partner_collection(access_id=self.access.pk, version=self.access.version, token=token)
        self.assertEqual(self.sponsor_balance(), 10000)
        other_order = self.buy(player=self.c)
        redeem_collection(actor_id=self.a.pk, token=issue_collection_token(other_order))
        self.assertEqual(self.sponsor_balance(), 20000)

    def test_manual_delivery_requires_reason_and_is_atomic(self):
        order = self.buy()
        with self.assertRaises(EconomyError):
            self.close(order)
        with patch("community.market_services._post", side_effect=EconomyError("Posting failed")):
            with self.assertRaises(EconomyError):
                close_order(actor_id=self.a.pk, order_id=order.pk, action="deliver", reason="Handed over")
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertEqual(self.sponsor_balance(), 0)
        close_order(actor_id=self.a.pk, order_id=order.pk, action="deliver", reason="Handed over")
        self.assertEqual(self.sponsor_balance(), 10000)

    def test_generic_mint_and_premature_delivery_credit_forbidden(self):
        order = self.buy()
        issuer = issuer_wallet()
        with self.assertRaises(EconomyError):
            _post(event_key=f"market:{order.pk}:sponsor_credit",
                  kind="mint", reason="sponsor_delivery", source_type="market_order",
                  source_id=order.pk, changes=[(issuer, -10000), (self.wallet, 10000)])
        self.redeem(order)
        txn = LedgerTransaction.objects.get(event_key=f"market:{order.pk}:sponsor_credit")
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=txn.pk, reason="Not lifecycle aware")
        with self.assertRaises(EconomyError):
            _post(event_key="fake-grant", kind="mint", reason="grant", source_type="market_order",
                  source_id=order.pk, changes=[(issuer, -10000), (self.wallet, 10000)])
        self.assertEqual(self.sponsor_balance(), 10000)

    def test_manager_sets_independent_rate_in_offer_form(self):
        session = self.client.session
        session["player_codename"] = self.ca
        session.save()
        url = reverse("community:offer_create")
        data = {"title": "Partner gift", "category": "product", "description": "One unit",
                "price": "15", "quantity": "10", "is_active": "on", "sponsor_credit": "10"}
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertFalse(MarketOffer.objects.filter(title="Partner gift").exists())
        data["sponsor"] = self.sponsor.pk
        self.assertEqual(self.client.post(url, data).status_code, 302)
        offer = MarketOffer.objects.get(title="Partner gift")
        self.assertEqual(offer.price_units, 15000)
        self.assertEqual(offer.sponsor_credit_units, 10000)
        self.assertEqual(offer.available_quantity, 10)
        self.assertEqual(self.sponsor_balance(), 0)
        self.assertContains(self.client.get(reverse("community:market_manage")), "Credit per delivery")

    def test_partner_wallet_is_private_and_reflects_confirmed_credits(self):
        url = reverse("community:partner", args=[self.access.link_id])
        order = self.buy()
        anonymous = self.client.get(url)
        self.assertNotContains(anonymous, 'id="partnerWalletBalance"')
        self.assertNotIn("wallet_balance", anonymous.context)
        self.assertNotContains(anonymous, order.buyer.name)
        self.client.post(url, {"action": "login", "pin": "82197463"})
        self.assertNotContains(self.client.get(url), 'id="partnerWalletBalance"')
        self.client.post(url, {"action": "owner_login", "pin": "13579246"})
        before = self.client.get(url)
        self.assertEqual(before.context["wallet_balance"], 0)
        self.assertEqual(before.context["recent_credits"], [])
        self.redeem(order)
        after = self.client.get(url)
        self.assertEqual(after.context["wallet_balance"], 10)
        self.assertEqual(len(after.context["recent_credits"]), 1)
        self.assertEqual(after.context["recent_credits"][0]["amount"], 10)
        self.assertEqual(after.context["recent_credits"][0]["title"], order.title_snapshot)
        self.assertEqual(after.context["recent_credits"][0]["buyer_name"], order.buyer.name)
        self.assertContains(after, order.buyer.name)
        self.assertContains(after, 'id="partnerWalletBalance"')
        other = Sponsor.objects.create(name="Partner B")
        configure_access(other, pin="12345678", owner_pin="24681357")
        other_url = reverse("community:partner", args=[other.partner_access.link_id])
        self.assertNotContains(self.client.get(other_url), 'id="partnerWalletBalance"')
        self.client.post(other_url, {"action": "login", "pin": "12345678"})
        self.client.post(other_url, {"action": "owner_login", "pin": "24681357"})
        isolated = self.client.get(other_url)
        self.assertEqual(isolated.context["wallet_balance"], 0)
        self.assertEqual(isolated.context["recent_credits"], [])
        self.assertNotContains(isolated, order.buyer.name)
        self.assertNotContains(self.client.get(url), 'id="partnerWalletBalance"')
        self.client.post(other_url, {"action": "logout"})
        self.assertNotContains(self.client.get(other_url), 'id="partnerWalletBalance"')
