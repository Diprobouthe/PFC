from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.admin.models import LogEntry
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from teams.models import Player
from friendly_games.models import PlayerCodename
from .models import LedgerEntry, LedgerTransaction, Sponsor, Wallet
from .services import EconomyError, _post, issuer_wallet, player_wallet, sponsor_wallet
from .market_services import treasury_summary
from .tests import make_players, award


class SponsorIdentityTests(TestCase):
    def setUp(self):
        self.root = get_user_model().objects.create_superuser(
            username="sponsor-admin", email="root@example.test", password="test-pass-123")
        self.add = reverse("admin:community_sponsor_add")
        self.list = reverse("admin:community_sponsor_changelist")

    @override_settings(COMMUNITY_ECONOMY_ENABLED=False)
    def test_admin_creates_zero_wallet_without_sporting_identity_or_ledger(self):
        self.client.force_login(self.root)
        players = Player.objects.count()
        codes = PlayerCodename.objects.count()
        response = self.client.post(self.add, {"name": "Example Sponsor", "is_active": "on"})
        self.assertEqual(response.status_code, 302)
        sponsor = Sponsor.objects.get(name="Example Sponsor")
        wallet = sponsor.wallet
        self.assertEqual(wallet.kind, Wallet.Kind.SPONSOR)
        self.assertEqual(wallet.key, f"sponsor:{sponsor.pk}")
        self.assertIsNone(wallet.player_id)
        self.assertEqual(wallet.balance_units, 0)
        self.assertEqual(sponsor_wallet(sponsor.pk).pk, wallet.pk)
        self.assertEqual(Player.objects.count(), players)
        self.assertEqual(PlayerCodename.objects.count(), codes)
        self.assertEqual(Wallet.objects.count(), 1)
        self.assertFalse(LedgerTransaction.objects.exists())
        self.assertFalse(LedgerEntry.objects.exists())
        self.assertContains(self.client.get(self.list), sponsor.name)
        change = reverse("admin:community_sponsor_change", args=[sponsor.pk])
        response = self.client.post(change, {"name": "Renamed Sponsor", "balance_units": 50000})
        self.assertEqual(response.status_code, 302)
        sponsor.refresh_from_db()
        wallet.refresh_from_db()
        self.assertFalse(sponsor.is_active)
        self.assertEqual(sponsor.name, "Renamed Sponsor")
        self.assertEqual(wallet.balance_units, 0)
        self.assertEqual(sponsor.wallet.pk, wallet.pk)
        self.assertEqual(LogEntry.objects.filter(user=self.root,
            content_type__app_label="community", content_type__model="sponsor",
            object_id=str(sponsor.pk)).count(), 2)
        self.assertEqual(self.client.post(reverse("admin:community_sponsor_delete",
            args=[sponsor.pk]), {"post": "yes"}).status_code, 403)

    def test_staff_cannot_create_sponsor_even_with_model_permissions(self):
        user = get_user_model().objects.create_user(
            username="sponsor-staff", password="test-pass-123", is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="community", content_type__model="sponsor"))
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.list).status_code, 403)
        self.assertEqual(self.client.post(self.add,
            {"name": "Unauthorized", "is_active": "on"}).status_code, 403)
        self.assertFalse(Sponsor.objects.exists())
        self.assertFalse(Wallet.objects.exists())

    @override_settings(COMMUNITY_ECONOMY_ENABLED=True)
    def test_owner_constraints_and_sponsor_ledger_guard(self):
        sponsor = Sponsor.objects.create(name="Partner")
        other = Sponsor.objects.create(name="Other partner")
        a, _, _ = make_players()
        wallet = sponsor_wallet(sponsor.pk)
        other_wallet = sponsor_wallet(other.pk)
        award(a)
        player = player_wallet(a.pk)
        issuer = issuer_wallet()
        before = treasury_summary()
        self.assertEqual(before["sponsors"], 0)
        self.assertEqual(before["outstanding"], before["players"] + before["sponsors"]
                         + before["escrow"] + before["treasury"])
        bad = [
            {"key": "bad1", "kind": "sponsor"},
            {"key": "bad2", "kind": "player", "sponsor": sponsor},
            {"key": "bad3", "kind": "sponsor", "player": a, "sponsor": sponsor},
            {"key": "bad4", "kind": "treasury", "sponsor": sponsor},
            {"key": "bad5", "kind": "sponsor", "sponsor": sponsor},
        ]
        for data in bad:
            with self.assertRaises(IntegrityError), transaction.atomic():
                Wallet.objects.create(**data)
        tx_count = LedgerTransaction.objects.count()
        for i, changes in enumerate([
            [(issuer, -1000), (wallet, 1000)],
            [(player, -1000), (wallet, 1000)],
            [(wallet, -1000), (other_wallet, 1000)],
        ]):
            with self.assertRaisesMessage(EconomyError, "Sponsor transactions are not enabled"):
                _post(event_key=f"sponsor-block:{i}", kind=LedgerTransaction.Kind.TRANSFER,
                      reason="test", source_type="test", source_id=str(i), changes=changes)
        self.assertEqual(LedgerTransaction.objects.count(), tx_count)
        self.assertEqual(treasury_summary(), before)
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance_units, 0)

    def test_same_name_distinct_business_wallets(self):
        a = Sponsor.objects.create(name="Chain", public_address="Athens 1")
        b = Sponsor.objects.create(name="Chain", public_address="Athens 2")
        self.assertNotEqual(a.pk, b.pk)
        self.assertNotEqual(sponsor_wallet(a.pk).pk, sponsor_wallet(b.pk).pk)
