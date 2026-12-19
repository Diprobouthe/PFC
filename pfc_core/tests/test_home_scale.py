"""Regression gates: page payloads must not grow with unrelated catalogue rows."""
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from courts.models import CourtComplex
from friendly_games.models import FriendlyGame
from matches.models import LiveScoreboard, Match
from pfc_core.views import _get_home_live_scoreboards
from teams.models import Team
from tournaments.models import Tournament


class LiveScoreScaleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        cls.tournament = Tournament.objects.create(
            name="Scale tournament", play_format="doublets",
            start_date=now, end_date=now,
        )
        a = Team.objects.create(name="Scale A")
        b = Team.objects.create(name="Scale B")
        matches = Match.objects.bulk_create([
            Match(tournament=cls.tournament, team1=a, team2=b,
                  status="active") for _ in range(12)
        ])
        games = FriendlyGame.objects.bulk_create([
            FriendlyGame(name=f"Live friendly {i}", status="READY",
                         match_number=f"{i:04d}") for i in range(35)
        ])
        rows = [LiveScoreboard(tournament_match=match) for match in matches]
        rows.extend(LiveScoreboard(friendly_game=game) for game in games)
        LiveScoreboard.objects.bulk_create(rows)
        old = FriendlyGame.objects.create(name="Closed friendly", status="COMPLETED", match_number="9900")
        LiveScoreboard.objects.update_or_create(friendly_game=old, defaults={"is_active": True})
        LiveScoreboard.objects.create(is_active=True)
        LiveScoreboard.objects.filter(friendly_game=games[0]).update(is_active=False)
        cls.expected_total = 46

    def test_home_preview_is_database_limited_and_count_is_exact(self):
        with CaptureQueriesContext(connection) as queries:
            total, preview = _get_home_live_scoreboards()
        self.assertEqual(total, self.expected_total)
        self.assertEqual(len(preview), 3)
        self.assertEqual(len(queries), 2)
        self.assertIn("LIMIT 3", queries[1]["sql"].upper())
        expected = [s.pk for s in LiveScoreboard.objects.select_related(
            "tournament_match", "friendly_game",
        ).filter(is_active=True).order_by("-updated_at", "-pk")
            if s.is_match_active()]
        self.assertEqual([s.pk for s in preview], expected[:3])
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["home_live_count"], len(expected))
        self.assertEqual(len(response.context["home_live_scoreboards"]), 3)

    def test_view_all_pages_and_kind_filter(self):
        url = reverse("live_scores_list")
        visited = []
        for n in (1, 2, 3):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(url, {"page": n})
            self.assertEqual(response.status_code, 200)
            page = response.context["page_obj"]
            self.assertEqual(page.paginator.count, self.expected_total)
            self.assertEqual(len(page.object_list), 20 if n < 3 else 6)
            visited.extend(row.pk for row in page.object_list)
            expected_limit = 20 if n < 3 else 6
            self.assertTrue(any(f"LIMIT {expected_limit}" in q["sql"].upper()
                                for q in queries))
        self.assertEqual(len(set(visited)), self.expected_total)
        tournaments = self.client.get(url, {"kind": "tournament"})
        self.assertEqual(tournaments.context["total_active"], 12)
        self.assertFalse(tournaments.context["friendly_scoreboards"])
        friendly = self.client.get(url, {"kind": "friendly", "page": 2})
        self.assertEqual(friendly.context["total_active"], 34)
        self.assertEqual(len(friendly.context["friendly_scoreboards"]), 14)
        self.assertFalse(friendly.context["tournament_scoreboards"])


class DefaultsScaleTests(TestCase):
    def test_defaults_do_not_serialize_global_venue_catalogue(self):
        now = timezone.now()
        self.enterContext(patch("django.utils.timezone.now", return_value=now))
        CourtComplex.objects.create(name="Local court", latitude=37.99, longitude=23.73)
        url = reverse("billboard:api_defaults")
        before = self.client.get(url)
        self.assertTrue(before.json()["manual_here_available"])
        self.assertNotIn("courts", before.json())
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Unrelated {i:04d}", latitude=48, longitude=2)
            for i in range(500)
        ])
        after = self.client.get(url)
        self.assertEqual(before.json(), after.json())
        self.assertEqual(len(before.content), len(after.content))


class ArrivalHintScaleTests(TestCase):
    def setUp(self):
        from friendly_games.models import PlayerCodename
        from teams.models import Player
        player = Player.objects.create(name="Arrival fixture", team=Team.objects.create(name="Arrival team"))
        code = PlayerCodename.objects.create(player=player, codename="ARR001")
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        self.url = reverse("home_presence_candidates")

    def lookup(self, latitude, longitude, **extra):
        return self.client.post(self.url, {"latitude": latitude, "longitude": longitude, **extra},
                                content_type="application/json")

    def test_home_and_local_lookup_independent_of_global_catalogue(self):
        from billboard.models import BillboardEntry
        # Exact client position (37.9949, 23.7349) is near a venue across
        # the grid edge, which must be returned from coarse (37.99, 23.73).
        edge = CourtComplex.objects.create(name="Edge venue", latitude=37.9950, longitude=23.7350)
        CourtComplex.objects.create(name="No coordinates")
        before = self.client.get(reverse("home"))
        self.assertNotIn("courts", before.context["home_presence_prompt"])
        first = self.lookup(37.99, 23.73)
        self.assertEqual(first.status_code, 200)
        self.assertEqual([v["id"] for v in first.json()["venues"]], [edge.pk])
        self.assertIn("no-store", first.headers["Cache-Control"])
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Remote venue {i}", latitude=48, longitude=2)
            for i in range(10000)
        ])
        after = self.client.get(reverse("home"))
        self.assertEqual(before.context["home_presence_prompt"], after.context["home_presence_prompt"])
        self.assertEqual(len(before.content), len(after.content))
        session_before = dict(self.client.session)
        with CaptureQueriesContext(connection) as queries:
            second = self.lookup(37.99, 23.73)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(first.content), len(second.content))
        self.assertTrue(any("LIMIT 201" in q["sql"].upper() for q in queries))
        # Standard middleware refreshes session expiry on every request.
        # Neither the session payload nor application data may record location.
        self.assertEqual(dict(self.client.session), session_before)
        writes = [q["sql"] for q in queries
                  if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
        self.assertTrue(all(q.lstrip().upper().startswith('UPDATE "DJANGO_SESSION"') for q in writes))
        self.assertFalse(BillboardEntry.objects.exists())

    def test_unknown_region_does_not_expand_to_global_nearest(self):
        CourtComplex.objects.create(name="Remote", latitude=48, longitude=2)
        response = self.lookup(37.99, 23.73)
        self.assertEqual(response.json(), {"ok": True, "venues": [], "truncated": False})

    def test_rejects_exact_invalid_or_extra_location_data(self):
        for lat, lon, extra in [
            (37.9941, 23.73, {}), (91, 23, {}), (37, 181, {}),
            (37.99, 23.73, {"accuracy": 10}), (True, 23, {}),
            ("NaN", 23, {}),
        ]:
            with self.subTest(lat=lat, lon=lon, extra=extra):
                self.assertEqual(self.lookup(lat, lon, **extra).status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        from django.test import Client
        self.assertEqual(Client().post(self.url, {"latitude": 37.99, "longitude": 23.73},
                                      content_type="application/json").status_code, 401)

    def test_dense_region_is_explicitly_truncated(self):
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Dense {i}", latitude=37.99, longitude=23.73)
            for i in range(205)
        ])
        result = self.lookup(37.99, 23.73).json()
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["venues"]), 200)

    def test_candidate_post_is_csrf_protected(self):
        from django.test import Client
        from django.conf import settings
        browser = Client(enforce_csrf_checks=True)
        browser.cookies[settings.SESSION_COOKIE_NAME] = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        CourtComplex.objects.create(name="Local", latitude=37.99, longitude=23.73)
        browser.get(reverse("home"))
        token = browser.cookies[settings.CSRF_COOKIE_NAME].value
        payload = {"latitude": 37.99, "longitude": 23.73}
        self.assertEqual(browser.post(self.url, payload, content_type="application/json").status_code, 403)
        self.assertEqual(browser.post(self.url, payload, content_type="application/json",
                                      HTTP_X_CSRFTOKEN=token).status_code, 200)
