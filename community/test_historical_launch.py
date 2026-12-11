from django.apps import apps
from django.test import TestCase, override_settings
from django.db.models import Sum
from django.utils import timezone
from datetime import timedelta
from unittest.mock import patch

from .tests import make_players
from .models import Wallet, LedgerTransaction, LedgerEntry, RewardPolicy
from .historical_launch import bootstrap
from .integration import pilot_config, _grant, private_wallet_summary

@override_settings(COMMUNITY_ECONOMY_ENABLED=True, COMMUNITY_HISTORICAL_LAUNCH=True,
                   COMMUNITY_PILOT_TIMEZONE="Europe/Athens")
class HistoricalLaunchTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.c.name = "NPC historical test"
        self.c.save(update_fields=["name"])
        # Production manifest IDs are not identities in a synthetic test database.
        # Scope the explicit exclusion list to this fixture; keep the real name filter.
        npc_ids = patch("community.historical_launch.NPC_IDS", frozenset({self.c.pk}))
        npc_ids.start()
        self.addCleanup(npc_ids.stop)

    def launch(self):
        return bootstrap(apps, opening={self.a.pk: 319000},
            expected_roster={self.a.pk, self.b.pk}, excluded_ids={self.c.pk})

    def test_opening_is_balanced_and_idempotent(self):
        self.assertIsNone(pilot_config())
        self.assertTrue(self.launch())
        self.assertFalse(self.launch())
        self.assertEqual(Wallet.objects.get(player=self.a).balance_units, 319000)
        self.assertEqual(Wallet.objects.get(player=self.b).balance_units, 0)
        self.assertFalse(Wallet.objects.filter(player=self.c).exists())
        self.assertEqual(Wallet.objects.get(kind="issuer").balance_units, -319000)
        self.assertEqual(LedgerEntry.objects.aggregate(s=Sum("delta_units"))["s"], 0)
        self.assertEqual(LedgerTransaction.objects.count(), 1)
        self.assertEqual(RewardPolicy.objects.get(pk=2).initial_units, 0)

    def test_live_reward_no_initial_or_replay(self):
        self.launch()
        config = pilot_config()
        self.assertIn(self.a.pk, config[0])
        self.assertIn(self.b.pk, config[0])
        self.assertNotIn(self.c.pk, config[0])
        _grant(config, self.b.pk, "presence", "billboard_entry", 10,
               config[1]-timedelta(seconds=1), daily=True)
        self.assertEqual(Wallet.objects.get(player=self.b).balance_units, 0)
        _grant(config, self.b.pk, "presence", "billboard_entry", 11, timezone.now(), daily=True)
        _grant(config, self.b.pk, "presence", "billboard_entry", 11, timezone.now(), daily=True)
        self.assertEqual(Wallet.objects.get(player=self.b).balance_units, 500)
        self.assertEqual(private_wallet_summary(self.a.pk)["balance"], 319)
        self.assertFalse(LedgerTransaction.objects.filter(reason="initial").exists())

    def test_numeric_id_collision_reproduces_missing_wallet_summary(self):
        self.launch()
        self.assertEqual(private_wallet_summary(self.a.pk)["balance"], 319)
        # Simulate a synthetic real player receiving a production NPC ID.
        with patch("community.historical_launch.NPC_IDS",
                   frozenset({self.a.pk, self.c.pk})):
            self.assertNotIn(self.a.pk, pilot_config()[0])
            self.assertIsNone(private_wallet_summary(self.a.pk))
            self.assertEqual(Wallet.objects.get(player=self.a).balance_units, 319000)
        self.assertEqual(private_wallet_summary(self.a.pk)["balance"], 319)

    def test_npc_id_and_name_exclusions_independently(self):
        # ID-only NPC: an ordinary-looking name must not bypass the explicit list.
        self.c.name = "Excluded by ID"
        self.c.save(update_fields=["name"])
        # Name-only NPC: a player outside the explicit list must still be excluded.
        named_npc = type(self.c).objects.create(name="PFC NPC test", team=self.c.team)
        self.launch()
        config = pilot_config()
        self.assertIn(self.a.pk, config[0])
        self.assertIn(self.b.pk, config[0])
        for npc in (self.c, named_npc):
            with self.subTest(player_id=npc.pk):
                self.assertNotIn(npc.pk, config[0])
                self.assertIsNone(private_wallet_summary(npc.pk))
                _grant(config, npc.pk, "presence", "billboard_entry", 123,
                       timezone.now(), daily=True)
                self.assertFalse(Wallet.objects.filter(player=npc).exists())
        self.assertEqual(LedgerTransaction.objects.count(), 1)

    def test_bad_roster_rolls_back(self):
        with self.assertRaises(RuntimeError):
            bootstrap(apps, opening={999999: 500}, expected_roster={999999},
                      excluded_ids=set())
        self.assertFalse(Wallet.objects.exists())
        self.assertFalse(RewardPolicy.objects.filter(pk=2).exists())

    def test_existing_wallet_refuses_bootstrap(self):
        Wallet.objects.create(key=f"player:{self.a.pk}", kind="player", player=self.a)
        with self.assertRaises(RuntimeError):
            self.launch()
        self.assertFalse(RewardPolicy.objects.filter(pk=2).exists())

    def test_wallet_currency_brand(self):
        from django.template.loader import render_to_string
        self.launch()
        html = render_to_string("community/partials/wallet_summary.html",
            {"community_wallet": private_wallet_summary(self.a.pk)})
        self.assertIn("Chinese Boules", html)
        self.assertIn("319 CB", html)
        self.assertNotIn("Community Credits", html)
