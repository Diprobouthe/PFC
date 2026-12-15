from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from friendly_games.models import FriendlyGame, FriendlyGamePlayer, FriendlyGameResult, PlayerCodename
from courts.models import Court, CourtComplex
from .integration import process_friendly
from matches.models import LiveScoreboard, ScoreUpdate
from practice.models import PracticeSession, Shot
from practice import pointing_scenarios
from tournaments.models import Tournament, TournamentCourt

from .helper_rewards import (capture_score_helper, capture_practice_helper,
    capture_super_melee_creator, reward_training_helpers, reward_super_melee, reward_score_helper)
from .models import HelperEvent, LedgerTransaction, Wallet
from .tests import make_players


class HelperRewardTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [
            PlayerCodename.objects.get_or_create(player=p)[0].codename
            for p in (self.a, self.b, self.c)]
        config = override_settings(
            COMMUNITY_ECONOMY_ENABLED=True,
            COMMUNITY_PILOT_PLAYER_IDS=",".join(str(p.pk) for p in (self.a, self.b, self.c)),
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=1)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens",
        )
        config.enable()
        self.addCleanup(config.disable)

    def test_score_helper_is_operator_not_delegated_player_and_once_per_game(self):
        venue = CourtComplex.objects.create(name="Physical", latitude=37.99, longitude=23.73)
        game = FriendlyGame.objects.create(name="Helper game", creator_player=self.a,
            court_complex=venue, started_at=timezone.now()-timedelta(minutes=20))
        FriendlyGamePlayer.objects.create(game=game, player=self.a, team="BLACK",
                                         position="MILIEU", codename_verified=True)
        FriendlyGamePlayer.objects.create(game=game, player=self.c, team="WHITE",
                                         position="MILIEU", codename_verified=True)
        board, _ = LiveScoreboard.objects.get_or_create(friendly_game=game)
        with patch("match_tracking.services.delegated_scorekeeper_codename_for_scoreboard",
                   return_value=self.ca):
            for i in (1, 2):
                update = ScoreUpdate.objects.create(scoreboard=board, team1_score=i,
                    team2_score=0, scorekeeper_codename=self.ca, update_type="increment")
                with self.captureOnCommitCallbacks(execute=True):
                    capture_score_helper(SimpleNamespace(session={"player_codename": self.cb}), board, update)
                    capture_score_helper(SimpleNamespace(session={"player_codename": self.ca}), board, update)
        self.assertFalse(Wallet.objects.exists())
        result = FriendlyGameResult.objects.create(game=game, submitted_by_team="BLACK",
            validated_by_team="WHITE", validation_action="agree", submitter_verified=True,
            validator_verified=True, submitter_codename=self.ca, validator_codename=self.cc)
        FriendlyGame.objects.filter(pk=game.pk).update(status="COMPLETED",
            validation_status="FULLY_VALIDATED", completed_at=timezone.now())
        # Virtual or short games cannot pay even a genuine delegated helper.
        virtual = CourtComplex.objects.create(name="Virtual Courts")
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=virtual)
        process_friendly(game.pk)
        for event in HelperEvent.objects.filter(kind="score"):
            reward_score_helper(event.pk)
        self.assertFalse(Wallet.objects.exists())
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=venue,
            started_at=result.submitted_at-timedelta(seconds=899))
        process_friendly(game.pk)
        self.assertFalse(Wallet.objects.exists())
        FriendlyGame.objects.filter(pk=game.pk).update(
            started_at=result.submitted_at-timedelta(minutes=15))
        process_friendly(game.pk)
        process_friendly(game.pk)
        self.assertEqual(Wallet.objects.get(player=self.b).balance_units, 100500)
        self.assertEqual(HelperEvent.objects.filter(kind="score").count(), 2)
        self.assertEqual(LedgerTransaction.objects.filter(reason="third_party_score").count(), 1)

    def test_score_helper_without_authorization_not_rewarded(self):
        game = FriendlyGame.objects.create(name="Helper game")
        board, _ = LiveScoreboard.objects.get_or_create(friendly_game=game)
        update = ScoreUpdate.objects.create(scoreboard=board, team1_score=1,
            team2_score=0, scorekeeper_codename=self.ca, update_type="increment")
        with patch("match_tracking.services.delegated_scorekeeper_codename_for_scoreboard",
                   return_value=None):
            capture_score_helper(SimpleNamespace(session={"player_codename": self.cb}), board, update)
        self.assertFalse(HelperEvent.objects.exists())

    def test_training_helper_only_for_persisted_delegated_shot_and_completed_pack(self):
        session = PracticeSession.objects.create(player_codename=self.ca, practice_type="pointing",
            drill_type=pointing_scenarios.PACK_ID, distance="7m", is_active=True)
        key = self.ca + ":pointing"
        grant = {"session_id": str(session.pk), "codename": self.ca, "practice_type": "pointing"}
        request = SimpleNamespace(session={"player_codename": self.cb})
        with patch("practice.views._practice_grants", return_value={key: grant}), patch(
                "practice.views._selected_practice_key", return_value=key):
            for i in range(15):
                shot = Shot.objects.create(session=session, outcome="far", atelier=i//3+1,
                                           shot_distance="7m")
                capture_practice_helper(request, session, shot)
        reward_training_helpers(session.pk)
        self.assertFalse(Wallet.objects.exists())
        session.end_session()
        reward_training_helpers(session.pk)
        reward_training_helpers(session.pk)
        self.assertEqual(Wallet.objects.get(player=self.b).balance_units, 100500)
        self.assertFalse(Wallet.objects.filter(player=self.a).exists())

    def test_super_melee_creator_reward_requires_finality_and_is_once(self):
        t = Tournament.objects.create(name="Helper Super Melee", play_format="doublets",
            start_date=timezone.now(), end_date=timezone.now()+timedelta(hours=2),
            is_melee=True, shuffle_players_after_round=True)
        virtual = CourtComplex.objects.create(name="PFC Virtual Courts")
        court = Court.objects.create(number=99191, is_available=True)
        virtual.courts.add(court)
        TournamentCourt.objects.create(tournament=t, court=court)
        capture_super_melee_creator(SimpleNamespace(session={"player_codename": self.ca}), t)
        with patch("tournaments.player_history._is_finalized_for_history", return_value=True):
            reward_super_melee(t.pk)
        self.assertFalse(Wallet.objects.exists())
        venue = CourtComplex.objects.create(name="Physical reward venue", latitude=37.99, longitude=23.73)
        virtual.courts.remove(court)
        venue.courts.add(court)
        reward_super_melee(t.pk)
        self.assertFalse(Wallet.objects.exists())
        with patch("tournaments.player_history._is_finalized_for_history", return_value=True):
            reward_super_melee(t.pk)
            reward_super_melee(t.pk)
        self.assertEqual(Wallet.objects.get(player=self.a).balance_units, 103000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="super_melee").count(), 1)
