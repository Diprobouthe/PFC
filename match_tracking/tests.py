import json
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from friendly_games.models import PlayerCodename
from matches.models import LiveScoreboard, Match, MatchPlayer
from teams.models import Player, Team
from tournaments.models import Tournament

from .services import BROWSER_DELEGATIONS_SESSION_KEY
from .models import MatchTrackingSession


class MatchTrackingBrowserDelegationTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.tournament = Tournament.objects.create(
            name="Tracking Delegation Test",
            play_format="doublets",
            start_date=now,
            end_date=now + timedelta(hours=2),
        )
        self.team1 = Team.objects.create(name="Tracking North", pin="771001")
        self.team2 = Team.objects.create(name="Tracking South", pin="771002")
        self.player1 = Player.objects.create(name="Tracking Player One", team=self.team1)
        self.player2 = Player.objects.create(name="Tracking Player Two", team=self.team2)
        self.codename1 = PlayerCodename.objects.create(player=self.player1, codename="TRK001")
        self.codename2 = PlayerCodename.objects.create(player=self.player2, codename="TRK002")
        self.match = Match.objects.create(
            tournament=self.tournament,
            team1=self.team1,
            team2=self.team2,
            status="active",
        )
        MatchPlayer.objects.create(match=self.match, player=self.player1, team=self.team1)
        MatchPlayer.objects.create(match=self.match, player=self.player2, team=self.team2)
        self.scoreboard, _ = LiveScoreboard.objects.get_or_create(tournament_match=self.match)

    def _authorize_with_qr(self, client, player, codename):
        session = client.session
        session["qr_resolved_codename"] = codename
        session.save()
        response = client.post(
            reverse("match_tracking:verify_participant", args=["match", self.match.id]),
            data=json.dumps({"player_id": player.id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        return response

    def test_qr_delegation_survives_reload_and_allows_shots_and_score(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)

        page = self.client.get(
            reverse("match_tracking:tracking_page", args=["match", self.match.id])
        )
        self.assertEqual(page.status_code, 200)
        restored = json.loads(page.context["browser_authorizations_json"])
        self.assertEqual([item["player_id"] for item in restored], [self.player1.id])

        shot = self.client.post(
            reverse("match_tracking:record_shot", args=["match", self.match.id]),
            data=json.dumps({"player_id": self.player1.id, "outcome": "hit"}),
            content_type="application/json",
        )
        self.assertEqual(shot.status_code, 200)
        self.assertTrue(shot.json()["ok"])

        score = self.client.post(
            reverse("update_scoreboard", args=[self.scoreboard.id]),
            data=json.dumps({"team1_score": 1, "team2_score": 0, "tracking_delegated": True}),
            content_type="application/json",
        )
        self.assertEqual(score.status_code, 200)
        self.assertTrue(score.json()["success"])
        self.assertEqual(score.json()["last_updated_by"], self.codename1.codename)

    def test_second_browser_does_not_inherit_database_authorization(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)

        other = Client()
        page = other.get(
            reverse("match_tracking:tracking_page", args=["match", self.match.id])
        )
        self.assertEqual(page.status_code, 200)
        self.assertEqual(json.loads(page.context["browser_authorizations_json"]), [])

        shot = other.post(
            reverse("match_tracking:record_shot", args=["match", self.match.id]),
            data=json.dumps({"player_id": self.player1.id, "outcome": "hit"}),
            content_type="application/json",
        )
        self.assertEqual(shot.status_code, 403)

        score = other.post(
            reverse("update_scoreboard", args=[self.scoreboard.id]),
            data=json.dumps({"team1_score": 1, "team2_score": 0, "tracking_delegated": True}),
            content_type="application/json",
        )
        self.assertEqual(score.status_code, 403)

    def test_first_authorized_player_remains_delegated_score_actor(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)
        self._authorize_with_qr(self.client, self.player2, self.codename2.codename)

        page = self.client.get(
            reverse("match_tracking:tracking_page", args=["match", self.match.id])
        )
        restored = json.loads(page.context["browser_authorizations_json"])
        self.assertEqual(
            [item["player_id"] for item in restored],
            [self.player1.id, self.player2.id],
        )

        score = self.client.post(
            reverse("update_scoreboard", args=[self.scoreboard.id]),
            data=json.dumps({
                "team1_score": 1,
                "team2_score": 0,
                "codename": self.codename2.codename,
                "tracking_delegated": True,
            }),
            content_type="application/json",
        )
        self.assertEqual(score.status_code, 200)
        self.assertEqual(score.json()["last_updated_by"], self.codename1.codename)

    def test_normal_score_page_keeps_existing_session_identity_even_with_tracking_delegation(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)

        session = self.client.session
        session["player_codename"] = self.codename2.codename
        session.save()

        score = self.client.post(
            reverse("update_scoreboard", args=[self.scoreboard.id]),
            data=json.dumps({
                "team1_score": 0,
                "team2_score": 1,
                "codename": "UNTRUSTED",
            }),
            content_type="application/json",
        )
        self.assertEqual(score.status_code, 200)
        self.assertTrue(score.json()["success"])
        self.assertEqual(score.json()["last_updated_by"], self.codename2.codename)

    def test_old_manual_end_route_cannot_stop_any_players_tracking(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)
        other = Client()
        self._authorize_with_qr(other, self.player2, self.codename2.codename)

        session = MatchTrackingSession.objects.get(
            match_type="match", match_pk=self.match.pk, status="active"
        )
        response = self.client.post(
            reverse("match_tracking:end_tracking_session", args=["match", self.match.id]),
            data="{}", content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        session.refresh_from_db()
        self.assertEqual(session.status, "active")
        self.assertTrue(session.authorizations.filter(player=self.player1, is_active=True).exists())
        self.assertTrue(session.authorizations.filter(player=self.player2, is_active=True).exists())

        shot = other.post(
            reverse("match_tracking:record_shot", args=["match", self.match.id]),
            data=json.dumps({"player_id": self.player2.id, "outcome": "hit"}),
            content_type="application/json",
        )
        self.assertEqual(shot.status_code, 200)

    def test_result_pending_validation_pauses_but_does_not_end_tracking(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)
        session = MatchTrackingSession.objects.get(
            match_type="match", match_pk=self.match.pk, status="active"
        )
        Match.objects.filter(pk=self.match.pk).update(status="waiting_validation")
        status_url = reverse("match_tracking:game_status_api", args=["match", self.match.id])
        response = self.client.get(status_url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["tracking_active"])
        session.refresh_from_db()
        self.assertEqual(session.status, "active")
        self.assertTrue(session.authorizations.filter(player=self.player1, is_active=True).exists())

        paused_shot = self.client.post(
            reverse("match_tracking:record_shot", args=["match", self.match.id]),
            data=json.dumps({"player_id": self.player1.id, "outcome": "hit"}),
            content_type="application/json",
        )
        self.assertEqual(paused_shot.status_code, 403)
        session.refresh_from_db()
        self.assertEqual(session.status, "active")

        Match.objects.filter(pk=self.match.pk).update(status="active")
        resumed = self.client.post(
            reverse("match_tracking:record_shot", args=["match", self.match.id]),
            data=json.dumps({"player_id": self.player1.id, "outcome": "hit"}),
            content_type="application/json",
        )
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(MatchTrackingSession.objects.filter(
            match_type="match", match_pk=self.match.pk
        ).count(), 1)

        Match.objects.filter(pk=self.match.pk).update(status="completed")
        ended = self.client.get(status_url)
        self.assertEqual(ended.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, "ended")
        self.assertFalse(session.authorizations.filter(is_active=True).exists())

    def test_completed_match_is_read_only_and_no_manual_end_button(self):
        self._authorize_with_qr(self.client, self.player1, self.codename1.codename)
        response = self.client.get(
            reverse("match_tracking:tracking_page", args=["match", self.match.id])
        )
        self.assertNotContains(response, 'id="btn-end-session"')


class MultiMatchTrackingTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.tournament = Tournament.objects.create(
            name="Multi Match Tracking Test", play_format="doublets",
            start_date=now, end_date=now + timedelta(hours=2),
        )
        self.teams = [
            Team.objects.create(name=f"Multi Team {i}", pin=f"88200{i}")
            for i in range(4)
        ]
        self.players = [
            Player.objects.create(name=f"Multi Player {i}", team=team)
            for i, team in enumerate(self.teams)
        ]
        self.codes = [
            PlayerCodename.objects.create(player=player, codename=f"MLT00{i}")
            for i, player in enumerate(self.players)
        ]
        self.matches = []
        for i in (0, 2):
            match = Match.objects.create(
                tournament=self.tournament, team1=self.teams[i],
                team2=self.teams[i+1], status="active",
            )
            for j in (i, i+1):
                MatchPlayer.objects.create(match=match, player=self.players[j], team=self.teams[j])
            self.matches.append(match)

    def scan(self, index, client=None, player_id=None):
        client = client or self.client
        session = client.session
        session["qr_resolved_codename"] = self.codes[index].codename
        session.save()
        return client.post(
            reverse("match_tracking:multi_authorize"),
            data=json.dumps({"player_id": player_id or self.players[index].id}),
            content_type="application/json",
        )

    def shot(self, match, player, client=None, match_type="match"):
        return (client or self.client).post(
            reverse("match_tracking:record_shot", args=[match_type, match.pk]),
            data=json.dumps({"player_id": player.id, "outcome": "hit"}),
            content_type="application/json",
        )

    def roster(self, client=None):
        response = (client or self.client).get(reverse("match_tracking:multi_players"))
        self.assertEqual(response.status_code, 200)
        return response.json()["players"]

    def test_only_scanned_players_across_matches_share_normal_shot_storage(self):
        from practice.models import Shot

        self.assertEqual(self.client.get(reverse("match_tracking:multi_tracking_page")).status_code, 200)
        self.assertEqual(self.roster(), [])
        for i, match in zip((0, 2), self.matches):
            response = self.scan(i)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["player"]["match_pk"], match.pk)
            self.assertEqual(self.shot(match, self.players[i]).status_code, 200)
        self.assertEqual({p["player_id"] for p in self.roster()}, {self.players[0].pk, self.players[2].pk})
        for i, match in zip((0, 2), self.matches):
            self.assertEqual(Shot.objects.filter(
                session__match_tracking_link__tracking_session__match_pk=match.pk,
                session__match_tracking_link__player=self.players[i],
            ).count(), 1)
        self.assertEqual(self.shot(self.matches[1], self.players[0]).status_code, 403)
        self.assertEqual(self.shot(self.matches[0], self.players[1]).status_code, 403)
        undo = self.client.post(
            reverse("match_tracking:undo_last_shot", args=["match", self.matches[0].pk]),
            data=json.dumps({"player_id": self.players[0].pk}),
            content_type="application/json",
        )
        self.assertEqual(undo.status_code, 200)
        self.assertEqual(Shot.objects.filter(
            session__match_tracking_link__tracking_session__match_pk=self.matches[1].pk,
        ).count(), 1)

    def test_qr_is_one_use_and_grant_is_browser_local_and_shot_only(self):
        self.assertEqual(self.scan(0).status_code, 200)
        self.assertEqual(self.client.post(
            reverse("match_tracking:multi_authorize"),
            data=json.dumps({"player_id": self.players[0].pk}),
            content_type="application/json",
        ).status_code, 403)
        self.assertEqual(self.scan(0, player_id=self.players[2].pk).status_code, 403)
        other = Client()
        self.assertEqual(self.roster(other), [])
        self.assertEqual(self.shot(self.matches[0], self.players[0], other).status_code, 403)
        scoreboard, _ = LiveScoreboard.objects.get_or_create(tournament_match=self.matches[0])
        score = self.client.post(
            reverse("update_scoreboard", args=[scoreboard.pk]),
            data=json.dumps({"team1_score": 1, "team2_score": 0, "tracking_delegated": True}),
            content_type="application/json",
        )
        self.assertEqual(score.status_code, 403)

    def test_ending_one_match_does_not_affect_other_or_grant_next_match(self):
        self.assertEqual(self.scan(0).status_code, 200)
        self.assertEqual(self.scan(2).status_code, 200)
        Match.objects.filter(pk=self.matches[0].pk).update(status="completed")
        self.assertEqual([p["player_id"] for p in self.roster()], [self.players[2].pk])
        self.assertEqual(self.shot(self.matches[0], self.players[0]).status_code, 403)
        self.assertEqual(self.shot(self.matches[1], self.players[2]).status_code, 200)
        self.assertEqual(self.scan(0).status_code, 409)
        next_match = Match.objects.create(
            tournament=self.tournament, team1=self.teams[0],
            team2=self.teams[1], status="active",
        )
        MatchPlayer.objects.create(match=next_match, player=self.players[0], team=self.teams[0])
        self.assertEqual(self.shot(next_match, self.players[0]).status_code, 403)
        self.assertEqual(self.scan(0).status_code, 200)
        self.assertEqual(self.shot(next_match, self.players[0]).status_code, 200)

    def test_friendly_game_and_tournament_match_can_coexist(self):
        from friendly_games.models import FriendlyGame, FriendlyGamePlayer

        Match.objects.filter(pk=self.matches[1].pk).update(status="completed")
        game = FriendlyGame.objects.create(
            name="Multi friendly", creator_player=self.players[2],
        )
        FriendlyGamePlayer.objects.create(game=game, player=self.players[2], team="BLACK", position="MILIEU")
        FriendlyGamePlayer.objects.create(game=game, player=self.players[3], team="WHITE", position="MILIEU")
        game.activate()
        self.assertEqual(game.status, "ACTIVE")
        self.assertEqual(self.scan(0).status_code, 200)
        response = self.scan(2)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["player"]["match_type"], "game")
        self.assertEqual(self.shot(game, self.players[2], match_type="game").status_code, 200)
        self.assertEqual({p["match_type"] for p in self.roster()}, {"match", "game"})


    def test_friendly_scoreboard_back_returns_to_game_detail(self):
        from friendly_games.models import FriendlyGame, FriendlyGamePlayer

        Match.objects.filter(pk=self.matches[1].pk).update(status="completed")
        game = FriendlyGame.objects.create(
            name="Friendly navigation", creator_player=self.players[2],
        )
        FriendlyGamePlayer.objects.create(game=game, player=self.players[2], team="BLACK", position="MILIEU")
        FriendlyGamePlayer.objects.create(game=game, player=self.players[3], team="WHITE", position="MILIEU")
        game.activate()
        scoreboard, _ = LiveScoreboard.objects.get_or_create(friendly_game=game)
        detail_url = reverse("friendly_games:game_detail", args=[game.pk])
        scoreboard_url = reverse("scoreboard_detail", args=[scoreboard.pk])
        session = self.client.session
        session["player_codename"] = self.codes[2].codename
        session["session_active"] = True
        session.save()

        scoreboard_page = self.client.get(scoreboard_url)
        self.assertEqual(scoreboard_page.status_code, 200)
        self.assertContains(scoreboard_page, f'id="scoreboard-back" href="{detail_url}"')
        detail_page = self.client.get(detail_url)
        self.assertEqual(detail_page.status_code, 200)
        self.assertContains(detail_page, f'href="{scoreboard_url}"')
        self.assertContains(detail_page, reverse("friendly_games:cancel_game", args=[game.pk]))

    def test_tournament_scoreboard_back_is_unchanged(self):
        scoreboard, _ = LiveScoreboard.objects.get_or_create(tournament_match=self.matches[0])
        page = self.client.get(reverse("scoreboard_detail", args=[scoreboard.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'id="scoreboard-back" href="{reverse("live_scores_list")}"')
