from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import close_old_connections, connection
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from teams.models import Player, Team
from .models import LedgerEntry, LedgerTransaction, RewardPolicy, Wallet
from .services import (EconomyDisabled, EconomyError, EventConflict,
                       InsufficientFunds, award_reward, refund_task,
                       reserve_task, reverse_transaction, settle_task)


def make_players():
    team = Team.objects.create(name="Economy test")
    return [Player.objects.create(name=f"Player {i}", team=team)
            for i in range(3)]


def award(player, reward="initial", source_type="game", source_id="42"):
    return award_reward(player_id=player.pk, reward=reward,
                        source_type=source_type, source_id=source_id)


def balance(player):
    return Wallet.objects.get(player=player).balance_units


@override_settings(COMMUNITY_ECONOMY_ENABLED=True)
class AccountingTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()

    def test_disabled_has_no_side_effects(self):
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            with self.assertRaises(EconomyDisabled):
                award(self.a)
        self.assertFalse(Wallet.objects.exists())
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_explorer_discovery_settlement_mints_once(self):
        from unittest.mock import patch
        from .models import Sponsor, PlaceDiscovery, ExplorerDecision
        from .explorer_moderation import settle_discovery
        place = Sponsor.objects.create(name="Explorer test", is_active=False)
        discovery = PlaceDiscovery.objects.create(sponsor=place, player=self.a,
                                                  proposed_at=timezone.now())
        decision = ExplorerDecision.objects.create(sponsor=place, discovery=discovery,
                                                    approved=True)
        self.assertFalse(LedgerTransaction.objects.filter(reason="explorer_discovery").exists())
        with patch("community.explorer_moderation.administrator_player", return_value=self.b), patch(
                "community.explorer_moderation.pilot_config",
                return_value=({self.a.pk}, decision.decided_at, None)):
            first = settle_discovery(decision.pk, administrator=object())
            second = settle_discovery(decision.pk, administrator=object())
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.kind, LedgerTransaction.Kind.MINT)
        self.assertEqual(balance(self.a), 5000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="explorer_discovery").count(), 1)
        self.assertEqual(Wallet.objects.get(key="issuer").balance_units, -5000)
        self.assertFalse(Wallet.objects.filter(key="treasury:pilot").exists())

    def test_partner_introduction_mints_once(self):
        from unittest.mock import patch
        from .models import Sponsor, PartnerIntroduction
        from .introduction_services import settle_introduction
        from invites.models import Invitation
        sponsor = Sponsor.objects.create(name="Introduction test", is_active=True)
        row = PartnerIntroduction.objects.create(sponsor=sponsor, player=self.a)
        with patch("community.introduction_services.administrator_player", return_value=self.b), patch(
                "community.introduction_services.pilot_config",
                return_value=({self.a.pk}, row.confirmed_at, None)):
            first = settle_introduction(row.pk, administrator=object())
            second = settle_introduction(row.pk, administrator=object())
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.kind, LedgerTransaction.Kind.MINT)
        self.assertEqual(balance(self.a), 20000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="partner_introduction").count(), 1)
        self.assertEqual(Invitation.objects.filter(sender=self.b, recipient=self.a).count(), 1)

    def test_initial_reward_is_once_per_player(self):
        a = award(self.a)
        b = award(self.a, source_id="different")
        self.assertEqual(a.pk, b.pk)
        self.assertEqual(balance(self.a), 100000)

    def test_reward_policy_changes_do_not_change_old_awards(self):
        award(self.a, "presence", "day", "2026-12-03")
        RewardPolicy.objects.create(version=2, effective_at=timezone.now(),
                                    presence_units=1000)
        award(self.a, "presence", "day", "2026-12-03")
        award(self.a, "presence", "day", "2026-12-04")
        self.assertEqual(balance(self.a), 1500)

    def test_reserve_settle_and_bonus(self):
        award(self.a)
        reserve_task(task_id="x", player_id=self.a.pk, units=50000)
        self.assertEqual(balance(self.a), 50000)
        kwargs = dict(task_id="x", recipient_units={self.b.pk: 30000,
                      self.c.pk: 20000}, bonus_bps=1000)
        first = settle_task(**kwargs)
        self.assertEqual(first.pk, settle_task(**kwargs).pk)
        self.assertEqual([balance(p) for p in (self.a, self.b, self.c)],
                         [55000, 30000, 20000])
        self.assertEqual(Wallet.objects.get(key="escrow:x").balance_units, 0)
        self.assertEqual(Wallet.objects.get(key="issuer").balance_units, -105000)
        with self.assertRaises(EventConflict):
            refund_task(task_id="x")
        for t in LedgerTransaction.objects.all():
            self.assertEqual(t.entries.aggregate(n=Sum("delta_units"))["n"], 0)
        for w in Wallet.objects.all():
            self.assertEqual(w.balance_units,
                             w.entries.aggregate(n=Sum("delta_units"))["n"] or 0)

    def test_reserve_rejects_overdraw_and_conflicting_replay(self):
        award(self.a)
        reserve_task(task_id="x", player_id=self.a.pk, units=80000)
        with self.assertRaises(InsufficientFunds):
            reserve_task(task_id="y", player_id=self.a.pk, units=30000)
        with self.assertRaises(EventConflict):
            reserve_task(task_id="x", player_id=self.a.pk, units=70000)
        self.assertEqual(balance(self.a), 20000)
        self.assertFalse(Wallet.objects.filter(key="escrow:y").exists())

    def test_refund_is_terminal_and_idempotent(self):
        award(self.a)
        reserve_task(task_id="x", player_id=self.a.pk, units=40000)
        first = refund_task(task_id="x")
        self.assertEqual(first.pk, refund_task(task_id="x").pk)
        self.assertEqual(balance(self.a), 100000)
        with self.assertRaises(EventConflict):
            settle_task(task_id="x", recipient_units={self.b.pk: 40000},
                        bonus_bps=1000)

    def test_bad_amounts_and_incomplete_distribution(self):
        award(self.a)
        for amount in (0, -1, 0.5, True):
            with self.assertRaises(EconomyError):
                reserve_task(task_id="x", player_id=self.a.pk, units=amount)
        reserve_task(task_id="x", player_id=self.a.pk, units=1000)
        with self.assertRaises(EconomyError):
            settle_task(task_id="x", recipient_units={self.b.pk: 999},
                        bonus_bps=1000)
        self.assertEqual(Wallet.objects.get(key="escrow:x").balance_units, 1000)

    def test_compensating_reversal_keeps_original(self):
        original = award(self.a, "friendly_participation")
        rev = reverse_transaction(transaction_id=original.pk, reason="audit")
        self.assertEqual(balance(self.a), 0)
        self.assertEqual(rev.reverses_id, original.pk)
        self.assertEqual(rev.pk, reverse_transaction(transaction_id=original.pk,
                                                     reason="audit").pk)
        self.assertEqual(LedgerTransaction.objects.count(), 2)


@override_settings(COMMUNITY_ECONOMY_ENABLED=True)
class ConcurrencyTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row-lock concurrency requires PostgreSQL")
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at": timezone.now() - timedelta(days=1)})
        self.a, _, _ = make_players()
        award(self.a)

    def _parallel(self, call):
        barrier = Barrier(2)
        def run(i):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return call(i)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, range(2)))

    def test_concurrent_award_is_exactly_once(self):
        results = self._parallel(lambda _: award(self.a, "presence", "day", "x").pk)
        self.assertEqual(results[0], results[1])
        self.assertEqual(balance(self.a), 100500)

    def test_concurrent_reservations_cannot_overspend(self):
        def reserve(i):
            try:
                reserve_task(task_id=f"parallel-{i}", player_id=self.a.pk, units=80000)
                return True
            except InsufficientFunds:
                return False
        self.assertEqual(sorted(self._parallel(reserve)), [False, True])
        self.assertEqual(balance(self.a), 20000)
