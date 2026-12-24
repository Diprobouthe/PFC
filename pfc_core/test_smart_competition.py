from datetime import timedelta
from unittest.mock import patch
from django.db import DatabaseError
from django.test import TestCase, RequestFactory
from django.utils import timezone
from teams.models import Team, Player
from tournaments.models import Tournament, TournamentTeam, MeleePlayer
from .smart_competition import active_competitions
from .smart_discovery import discovery_page


class SmartCompetitionTests(TestCase):
    def setUp(self):
        self.team = Team.objects.create(name="Competition team")
        self.player = Player.objects.create(name="Participant", team=self.team)
        self.other = Player.objects.create(name="Outsider", team=Team.objects.create(name="Other team"))
        self.now = timezone.now()

    def event(self, **kwargs):
        data = dict(name="Event", play_format="doublets",
                    start_date=self.now-timedelta(hours=2),
                    end_date=self.now+timedelta(days=1),
                    current_round_number=1)
        data.update(kwargs)
        return Tournament.objects.create(**data)

    def ids(self, player=None):
        return {row["id"] for row in active_competitions(player or self.player)}

    def test_melee_round_gap_without_match(self):
        event = self.event(is_melee=True, melee_format="doublets",
                           shuffle_players_after_round=True)
        MeleePlayer.objects.create(tournament=event, player=self.player)
        self.assertEqual(self.ids(), {event.pk})
        self.assertEqual(self.ids(self.other), set())

    def test_team_registration_all_formats(self):
        expected = set()
        for fmt, _ in Tournament.TOURNAMENT_FORMATS:
            event = self.event(format=fmt)
            TournamentTeam.objects.create(tournament=event, team=self.team)
            expected.add(event.pk)
        self.assertEqual(self.ids(), expected)
        self.assertEqual(self.ids(self.other), set())

    def test_inactive_future_expired_completed_archived_excluded(self):
        for fields in (dict(is_active=False), dict(is_archived=True),
                       dict(automation_status="completed"),
                       dict(start_date=self.now+timedelta(hours=1)),
                       dict(end_date=self.now-timedelta(hours=1))):
            event = self.event(is_melee=True, **fields)
            MeleePlayer.objects.create(tournament=event, player=self.player)
        self.assertEqual(self.ids(), set())

    def test_inactive_team_excluded(self):
        event = self.event()
        TournamentTeam.objects.create(tournament=event, team=self.team, is_active=False)
        self.assertEqual(self.ids(), set())

    def test_context_failure_preserves_discovery(self):
        request = RequestFactory().get("/my-matches/")
        with (patch("pfc_core.smart_competition.Tournament.objects.filter",
                    side_effect=DatabaseError("optional context unavailable")),
              patch("pfc_core.smart_review_prompt.review_prompt", return_value=None),
              patch("pfc_core.smart_discovery.public_business_list", return_value=[{"id": 1}]),
              patch("pfc_core.smart_discovery.render") as render,
              self.assertLogs("pfc_core.smart_competition", level="ERROR")):
            discovery_page(request, codename="TEST", player=self.player)
            context = render.call_args.args[2]
            self.assertEqual(context["competitions"], [])
            self.assertEqual(context["businesses"], [{"id": 1}])

    def test_context_preserves_business_suggestions(self):
        event = self.event(is_melee=True)
        MeleePlayer.objects.create(tournament=event, player=self.player)
        with (patch("pfc_core.smart_discovery.public_business_list", return_value=[{"id": 1}]),
              patch("pfc_core.smart_discovery.render") as render):
            discovery_page(RequestFactory().get("/my-matches/"), codename="TEST", player=self.player)
            context = render.call_args.args[2]
            self.assertEqual(context["competitions"][0]["id"], event.pk)
            self.assertEqual(context["businesses"], [{"id": 1}])
