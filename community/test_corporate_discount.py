from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from django.db import transaction

from . import corporate_discount, discount_redemption as qr, representative_services
from .models import DiscountPass, LedgerTransaction, Wallet
from .services import EconomyError
from .test_discount_redemption import RedemptionFixture


class CorporateDiscountTests(RedemptionFixture, TestCase):
    def setUp(self):
        self.setup_redemption()
        self.business = self.sponsors[0]
        self.business.corporate_discount_enabled = True
        self.business.corporate_discount_tier = "gold"
        self.business.messaging_representative = self.b
        self.business.save()

    def claim(self, player=None):
        return corporate_discount.claim(player_id=(player or self.b).pk, business_id=self.business.pk)

    def test_company_monthly_pass_no_wallet_and_no_self_redemption(self):
        ledger = LedgerTransaction.objects.count()
        wallets = list(Wallet.objects.order_by("pk").values_list("pk", "balance_units"))
        privilege = self.claim()
        self.assertEqual(self.claim().pk, privilege.pk)
        self.assertIsNone(privilege.player_id)
        self.assertEqual(privilege.business_id, self.business.pk)
        self.assertEqual(privilege.cost_units, 0)
        self.assertEqual(privilege.tier, "gold")
        with self.assertRaises(EconomyError):
            self.claim(self.c)
        with self.assertRaises(EconomyError):
            qr.issue_qr(player_id=self.c.pk, pass_id=privilege.pk)
        token = qr.issue_qr(player_id=self.b.pk, pass_id=privilege.pk)
        with self.assertRaises(EconomyError):
            self.preview(token, 0)
        confirmation = self.preview(token, 1)[3]
        self.redeem(confirmation, 1)
        with self.assertRaises(EconomyError):
            self.redeem(confirmation, 1)
        self.assertEqual(qr.remaining(privilege, self.sponsors[1].pk), (2, 1))
        self.assertEqual(LedgerTransaction.objects.count(), ledger)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("pk", "balance_units")), wallets)
        self.assertEqual(DiscountPass.objects.filter(player=self.b).count(), 1)

    def test_representative_change_invalidates_qr_but_not_pass(self):
        privilege = self.claim()
        token = qr.issue_qr(player_id=self.b.pk, pass_id=privilege.pk)
        confirmation = self.preview(token, 1)[3]
        with transaction.atomic():
            business = type(self.business).objects.select_for_update().get(pk=self.business.pk)
            representative_services.change_representative(business, self.c.pk, timezone.now())
        with self.assertRaises(EconomyError):
            self.redeem(confirmation, 1)
        with self.assertRaises(EconomyError):
            self.claim()
        with self.assertRaises(EconomyError):
            qr.issue_qr(player_id=self.b.pk, pass_id=privilege.pk)
        self.assertEqual(self.claim(self.c).pk, privilege.pk)
        self.assertEqual(qr.remaining(privilege)[0], 3)

    def test_next_month_and_opt_out(self):
        privilege = self.claim()
        with patch("community.corporate_discount.timezone.now", return_value=privilege.expires_at + timedelta(seconds=1)):
            next_pass = self.claim()
            self.assertNotEqual(privilege.pk, next_pass.pk)
            self.assertNotEqual(privilege.business_period, next_pass.business_period)
        self.business.corporate_discount_enabled = False
        self.business.save(update_fields=["corporate_discount_enabled"])
        with self.assertRaises(EconomyError):
            self.claim()
        with self.assertRaises(EconomyError):
            qr.issue_qr(player_id=self.b.pk, pass_id=privilege.pk)
