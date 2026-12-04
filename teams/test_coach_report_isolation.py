from pathlib import Path
from unittest.mock import patch
import subprocess

from django.test import TestCase
from django.urls import reverse

from teams.models import Player, PlayerProfile, Team
from friendly_games.models import PlayerCodename


class CoachIsolationTests(TestCase):
    def setUp(self):
        team = Team.objects.create(name="Coach isolation test", pin="CI1234")
        self.player = Player.objects.create(name="Diagnostic player", team=team)
        PlayerProfile.objects.get_or_create(player=self.player)
        self.code = PlayerCodename.objects.get_or_create(player=self.player)[0].codename
        self.url = reverse("ai_coach_report", args=[self.player.pk])

    def login(self):
        session = self.client.session
        session["player_codename"] = self.code
        session["session_active"] = True
        session.save()

    @patch("teams.coach_report_http.subprocess.run")
    def test_denied_before_child_process(self, run):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        run.assert_not_called()

    @patch("teams.coach_report_http.subprocess.run")
    def test_private_pdf_and_cleanup(self, run):
        self.login()
        def render(command, **kwargs):
            self.assertEqual(command[2], "teams.coach_report_worker")
            self.assertEqual(command[3], str(self.player.pk))
            self.assertEqual(kwargs["env"]["TOURNAMENT_LINEUP_CLOCK_ENABLED"], "false")
            self.assertEqual(kwargs["timeout"], 60)
            Path(command[-1]).write_bytes(b"%PDF-1.4 synthetic")
        run.side_effect = render
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response.content, b"%PDF-1.4 synthetic")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(Path(run.call_args.args[0][-1]).exists())

    @patch("teams.coach_report_http.subprocess.run")
    def test_timeout_does_not_leave_renderer_locked(self, run):
        self.login()
        run.side_effect = subprocess.TimeoutExpired(cmd="worker", timeout=60)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "10")
        run.side_effect = lambda cmd, **kwargs: Path(cmd[-1]).write_bytes(b"%PDF-1.4 retry")
        self.assertEqual(self.client.get(self.url).status_code, 200)

    @patch("teams.coach_report_http._admission.acquire", return_value=False)
    @patch("teams.coach_report_http.subprocess.run")
    def test_overload_does_not_spawn_more_children(self, run, acquire):
        self.login()
        self.assertEqual(self.client.get(self.url).status_code, 503)
        run.assert_not_called()
