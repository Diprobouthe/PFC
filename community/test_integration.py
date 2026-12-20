from datetime import timedelta
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from billboard.models import BillboardEntry
from courts.models import CourtComplex
from friendly_games.models import FriendlyGame, FriendlyGamePlayer, FriendlyGameResult, PlayerCodename
from practice.models import PracticeSession, Shot
from practice import pointing_scenarios
from .integration import (process_presence, process_friendly, process_training,
                          schedule_reward, private_wallet_summary)
from .models import LedgerTransaction, Wallet
from .tests import make_players


class IntegrationTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [
            PlayerCodename.objects.get_or_create(player=p)[0].codename
            for p in (self.a, self.b, self.c)]
        self.config = override_settings(
            COMMUNITY_ECONOMY_ENABLED=True,
            COMMUNITY_PILOT_PLAYER_IDS=f"{self.a.pk},{self.b.pk}",
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=1)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens",
        )
        self.config.enable()
        self.addCleanup(self.config.disable)
        self.court = CourtComplex.objects.create(name="Pilot", latitude=37.99, longitude=23.73)

    def balance(self, p):
        return Wallet.objects.get(player=p).balance_units

    def presence(self, **kw):
        fields = dict(codename=self.ca, action_type="AT_COURTS", court_complex=self.court,
                      location_verification="normal_radius")
        fields.update(kw)
        return BillboardEntry.objects.create(**fields)

    def test_presence_once_per_actual_day_with_provenance(self):
        first = self.presence()
        second = self.presence(scheduled_date=timezone.localdate()-timedelta(days=5))
        process_presence(first.pk)
        process_presence(second.pk)
        self.assertEqual(self.balance(self.a), 100500)
        reward = LedgerTransaction.objects.get(reason="presence")
        self.assertEqual(reward.source_id, str(first.pk))

    def test_invalid_or_nonpilot_presence(self):
        for row in (self.presence(location_verification=""),
                    self.presence(presence_source="friendly_game"),
                    self.presence(codename=self.cc)):
            process_presence(row.pk)
        self.assertFalse(Wallet.objects.exists())

    def test_disabled_or_no_roster(self):
        row = self.presence()
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            process_presence(row.pk)
        with override_settings(COMMUNITY_PILOT_PLAYER_IDS=""):
            process_presence(row.pk)
        self.assertFalse(Wallet.objects.exists())

    def test_history_before_start_not_rewarded(self):
        row = self.presence()
        with override_settings(COMMUNITY_PILOT_START=(timezone.now()+timedelta(days=1)).isoformat()):
            process_presence(row.pk)
        self.assertFalse(Wallet.objects.exists())

    def game(self, **kw):
        duration = kw.pop("duration", timedelta(minutes=20))
        venue = kw.pop("venue", self.court)
        game = FriendlyGame.objects.create(name="Pilot game", creator_player=self.a,
            status="COMPLETED", validation_status="FULLY_VALIDATED", court_complex=venue,
            started_at=timezone.now()-duration if duration is not None else None,
            completed_at=timezone.now(), black_team_score=13, white_team_score=8)
        for p, side in [(self.a, "BLACK"), (self.b, "WHITE"), (self.c, "WHITE")]:
            FriendlyGamePlayer.objects.create(game=game, player=p, team=side,
                position="MILIEU", codename_verified=True)
        fields = dict(game=game, submitted_by_team="BLACK", validated_by_team="WHITE",
                      validation_action="agree", submitter_verified=True, validator_verified=True,
                      submitter_codename=self.ca, validator_codename=self.cb)
        fields.update(kw)
        FriendlyGameResult.objects.create(**fields)
        # FriendlyGame.save() resets the initial status when allocating its
        # match number. Persist the final state after creation, as the real
        # validation flow does; otherwise this fixture is still waiting.
        game.status = "COMPLETED"
        game.save(update_fields=["status"])
        game.refresh_from_db()
        self.assertEqual(game.status, "COMPLETED")
        return game

    def test_separate_venue_operation_and_reward_permissions(self):
        self.court.community_rewards_enabled = False
        self.court.save(update_fields=["community_rewards_enabled"])
        self.assertTrue(self.court.allows_physical_operation())
        process_presence(self.presence().pk)
        process_friendly(self.game().pk)
        self.assertFalse(Wallet.objects.exists())
        self.court.operational_enabled = False
        self.court.community_rewards_enabled = True
        self.court.save(update_fields=["operational_enabled", "community_rewards_enabled"])
        process_presence(self.presence().pk)
        process_friendly(self.game().pk)
        self.assertFalse(Wallet.objects.exists())

    def test_friendly_roles_and_replay(self):
        g = self.game()
        process_friendly(g.pk)
        process_friendly(g.pk)
        self.assertEqual(self.balance(self.a), 102000)
        self.assertEqual(self.balance(self.b), 101000)
        self.assertFalse(Wallet.objects.filter(player=self.c).exists())
        self.assertEqual(LedgerTransaction.objects.filter(source_type="friendly_game").count(), 5)

    def test_virtual_short_missing_start_and_missing_venue_never_mint(self):
        virtual = CourtComplex.objects.create(name="Virtual Courts")
        short = self.game()
        FriendlyGame.objects.filter(pk=short.pk).update(
            started_at=short.result.submitted_at-timedelta(seconds=899))
        for game in (self.game(venue=virtual), self.game(venue=None),
                     self.game(duration=None), short):
            process_friendly(game.pk)
            game.refresh_from_db()
            self.assertEqual(game.status, "COMPLETED")
        self.assertFalse(Wallet.objects.exists())
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_exact_fifteen_minute_boundary_and_delayed_validation(self):
        game = self.game()
        FriendlyGame.objects.filter(pk=game.pk).update(
            started_at=game.result.submitted_at-timedelta(minutes=15))
        process_friendly(game.pk)
        self.assertEqual(self.balance(self.a), 102000)
        short = self.game()
        FriendlyGame.objects.filter(pk=short.pk).update(
            started_at=short.result.submitted_at-timedelta(seconds=899),
            completed_at=short.result.submitted_at+timedelta(hours=1))
        process_friendly(short.pk)
        self.assertEqual(self.balance(self.a), 102000)

    def test_disagree_or_partial_never_mints(self):
        for g in (self.game(validation_action="disagree"),
                  self.game(validator_verified=False)):
            process_friendly(g.pk)
        self.assertFalse(Wallet.objects.exists())

    def test_actual_validation_hook(self):
        g = self.game()
        g.status = "PENDING_VALIDATION"
        g.validation_status = "PARTIALLY_VALIDATED"
        g.save()
        result = g.result
        result.validated_by_team = None
        result.validation_action = None
        result.validator_verified = False
        result.save()
        with patch("matches.rating_integration.update_friendly_game_ratings",
                   return_value={"success": True}):
            with self.captureOnCommitCallbacks(execute=True):
                result.validate_result("WHITE", "agree", self.cb)
        self.assertEqual(self.balance(self.a), 102000)

    def training(self, count, **kw):
        fields = dict(player_codename=self.ca, practice_type="pointing",
                      drill_type=pointing_scenarios.PACK_ID, distance="7m",
                      is_active=False, ended_at=timezone.now())
        fields.update(kw)
        session = PracticeSession.objects.create(**fields)
        for i in range(count):
            Shot.objects.create(session=session, outcome="far", atelier=i//3+1,
                                shot_distance="7m")
        return session

    def test_training_full_pack_only_and_daily(self):
        process_training(self.training(14).pk)
        self.assertFalse(Wallet.objects.exists())
        process_training(self.training(15, distance="ing").pk)
        self.assertFalse(Wallet.objects.exists())
        process_training(self.training(15).pk)
        process_training(self.training(15).pk)
        self.assertEqual(self.balance(self.a), 100500)

    def test_callback_after_commit_and_rollback(self):
        row = self.presence()
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                schedule_reward("presence", row.pk)
                transaction.set_rollback(True)
        self.assertFalse(Wallet.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            schedule_reward("presence", row.pk)
        self.assertEqual(self.balance(self.a), 100500)

    def test_failure_does_not_break_source_operation(self):
        row = self.presence()
        with patch.dict("community.integration.PROCESSORS", {"presence": lambda _: 1/0}):
            with self.assertLogs("community.integration", level="ERROR"):
                with self.captureOnCommitCallbacks(execute=True):
                    schedule_reward("presence", row.pk)
        self.assertTrue(BillboardEntry.objects.filter(pk=row.pk).exists())

    def test_wallet_summary_read_only(self):
        self.assertEqual(private_wallet_summary(self.a.pk), {"pending": True})
        self.assertIsNone(private_wallet_summary(self.c.pk))
        self.assertFalse(Wallet.objects.exists())
        process_presence(self.presence().pk)
        self.assertEqual(private_wallet_summary(self.a.pk)["balance"], 100.5)
        self.assertEqual(private_wallet_summary(self.a.pk)["earned"], 0.5)
