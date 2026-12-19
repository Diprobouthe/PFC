"""Regression tests for the distinction between permanent game identity and join code."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import threading
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from courts.models import CourtComplex
from friendly_games.join_codes import join_game_url
from friendly_games.models import (
    FriendlyGame, FriendlyGamePlayer, FriendlyJoinCodeUnavailable, JOIN_CODE_RANDOM_ATTEMPTS,
)
from teams.models import Player, Team


class ReusableJoinCodeTests(TestCase):
    def make_game(self, code, *, status="WAITING_FOR_PLAYERS", name="Friendly test", **kwargs):
        return FriendlyGame.objects.create(
            name=name, match_number=code, status=status, **kwargs,
        )

    def preview(self, code, **kwargs):
        return self.client.get(reverse("friendly_games:game_preview_api"), {
            "match_number": code, **kwargs,
        })

    def join(self, code, **kwargs):
        return self.client.post(reverse("friendly_games:join_game"), {
            "match_number": code, "team": "WHITE", "position": "MILIEU",
            "player_name": "Guest waiting on preview", **kwargs,
        })

    def test_all_historical_codes_can_be_reused_without_modifying_history(self):
        FriendlyGame.objects.bulk_create([
            FriendlyGame(name=f"Archive {n}", match_number=f"{n:04d}", status="COMPLETED",
                         black_team_score=13, white_team_score=5)
            for n in range(10_000)
        ])
        old = FriendlyGame.objects.get(match_number="0042")
        with patch("friendly_games.models.generate_match_number", return_value="0042"):
            new = FriendlyGame.objects.create(name="New game")
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(new.match_number, "0042")
        self.assertEqual(FriendlyGame.objects.count(), 10_001)
        old.refresh_from_db()
        self.assertEqual((old.match_number, old.status, old.black_team_score, old.white_team_score),
                         ("0042", "COMPLETED", 13, 5))
        self.assertEqual(self.preview("0042").json()["game"]["id"], new.pk)

    def test_constraint_prevents_multiple_open_reservations(self):
        old = self.make_game("0123", status="DRAFT")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_game("0123")
        old.status = "ACTIVE"
        old.save(update_fields=["status"])
        current = self.make_game("0123")
        self.assertNotEqual(old.pk, current.pk)
        self.assertEqual(self.preview("0123").json()["game"]["id"], current.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FriendlyGame.objects.filter(pk=old.pk).update(status="WAITING_FOR_PLAYERS")
        old.refresh_from_db()
        self.assertEqual(old.status, "ACTIVE")

    def test_no_loop_on_exhaustion_and_fallback_uses_last_free_code(self):
        FriendlyGame.objects.bulk_create([
            FriendlyGame(name=f"Open {n}", match_number=f"{n:04d}", status="WAITING_FOR_PLAYERS")
            for n in range(9_999)
        ])
        with patch("friendly_games.models.generate_match_number", return_value="0000") as generate:
            last = FriendlyGame.objects.create(name="Last available code")
            self.assertEqual(last.match_number, "9999")
            self.assertEqual(generate.call_count, JOIN_CODE_RANDOM_ATTEMPTS)
            with self.assertRaises(FriendlyJoinCodeUnavailable):
                FriendlyGame.objects.create(name="Full pool")
        self.assertEqual(FriendlyGame.objects.count(), 10_000)

    def test_timed_out_open_code_can_be_reclaimed_but_started_game_is_untouched(self):
        expired = self.make_game("0077", expires_at=timezone.now() - timedelta(seconds=1))
        started = self.make_game("0077", status="ACTIVE", expires_at=expired.expires_at)
        self.assertNotEqual(self.preview("0077").status_code, 200)
        with patch("friendly_games.models.generate_match_number", return_value="0077"):
            game = FriendlyGame.objects.create(name="New reservation")
        expired.refresh_from_db()
        started.refresh_from_db()
        self.assertEqual(expired.status, "EXPIRED")
        self.assertEqual(started.status, "ACTIVE")
        self.assertEqual(game.match_number, "0077")

    def test_stale_preview_and_legacy_form_cannot_join_new_game(self):
        old = self.make_game("1981")
        old_preview = self.preview("1981").json()
        old.status = "COMPLETED"
        old.save(update_fields=["status"])
        new = self.make_game("1981", name="Unrelated game")
        self.assertEqual(old_preview["game"]["id"], old.pk)
        player_count = Player.objects.count()

        # Old form with a permanent ID; old browser form without one.
        for data in ({"game_id": old.pk}, {}):
            response = self.join("1981", **data)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(Player.objects.count(), player_count)
            self.assertFalse(FriendlyGamePlayer.objects.filter(game=new).exists())

        # A fresh look up intentionally resolves the *current* reservation.
        self.assertEqual(self.preview("1981").json()["game"]["id"], new.pk)
        response = self.join("1981", game_id=new.pk)
        self.assertRedirects(response, reverse("friendly_games:game_detail", args=[new.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(new.players.count(), 1)
        self.assertEqual(old.players.count(), 0)
        old.refresh_from_db()
        self.assertEqual(old.status, "COMPLETED")

    def test_id_bound_and_legacy_links_are_safe_after_reuse(self):
        old = self.make_game("0543")
        old_link = join_game_url(old)
        old.status = "CANCELLED"
        old.save(update_fields=["status"])
        new = self.make_game("0543", name="Current game")
        join_url = reverse("friendly_games:join_game")
        for url in (old_link, join_url + "?match_number=0543"):
            response = self.client.get(url)
            self.assertIsNone(response.context["prefill_game"])
            self.assertEqual(response.context["prefill_match_number"], "")
        self.assertEqual(self.preview("0543", game_id=old.pk).status_code, 404)
        self.assertEqual(self.client.get(join_game_url(new)).context["prefill_game"].pk, new.pk)
        self.assertContains(self.client.get(join_game_url(new)), f'id="fGameId" value="{new.pk}"')
        self.assertEqual(self.preview("0543", game_id=new.pk).json()["game"]["id"], new.pk)

    def test_legacy_unambiguous_link_and_join_still_work(self):
        game = self.make_game("0001")
        response = self.client.get(reverse("friendly_games:join_game"), {"match_number": "0001"})
        self.assertEqual(response.context["prefill_game"].pk, game.pk)
        self.assertEqual(self.join("0001").status_code, 302)
        self.assertEqual(game.players.count(), 1)

    def test_non_joinable_history_is_never_changed_by_preview(self):
        for index, status in enumerate(("ACTIVE", "PENDING_VALIDATION", "COMPLETED", "CANCELLED", "EXPIRED", "READY")):
            code = f"{index:04d}"
            game = self.make_game(code, status=status, expires_at=timezone.now() - timedelta(hours=4))
            self.assertNotEqual(self.preview(code).status_code, 200)
            game.refresh_from_db()
            self.assertEqual(game.status, status)

    def test_smart_router_keeps_selection_but_binds_link_to_game(self):
        from pfc_core.smart_router import _resolve_nearby_friendly_games

        complex_ = CourtComplex.objects.create(name="Join-code test complex")
        team = Team.objects.create(name="Router join-code test team")
        player = Player.objects.create(name="Router viewer", team=team)
        game = self.make_game("2391", court_complex=complex_)
        request = RequestFactory().get("/")
        request.session = {}
        with patch("pfc_core.smart_router._get_player_court_complex", return_value=complex_.pk):
            result = _resolve_nearby_friendly_games(request, player)
        self.assertEqual(parse_qs(urlsplit(result["url"]).query),
                         {"match_number": ["2391"], "game_id": [str(game.pk)]})


class JoinCodeConcurrencyTests(TransactionTestCase):
    def test_two_creators_racing_for_same_code_both_get_distinct_reservations(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL concurrent unique-index enforcement")
        barrier = threading.Barrier(2)
        state = threading.local()
        original = FriendlyGame.generate_match_number

        def collide_once(instance):
            if not getattr(state, "attempted", False):
                state.attempted = True
                barrier.wait(timeout=15)
                return "0066"
            return original(instance)

        def create(name):
            close_old_connections()
            try:
                game = FriendlyGame.objects.create(name=name)
                return game.pk, game.match_number
            finally:
                close_old_connections()

        with patch.object(FriendlyGame, "generate_match_number", collide_once):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(create, ("Creator A", "Creator B")))
        self.assertEqual(len({pk for pk, _ in results}), 2)
        self.assertEqual(len({code for _, code in results}), 2)
        self.assertIn("0066", {code for _, code in results})
        self.assertEqual(FriendlyGame.objects.filter(status="WAITING_FOR_PLAYERS").count(), 2)
