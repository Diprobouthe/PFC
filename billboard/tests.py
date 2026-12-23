from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from billboard.models import BillboardEntry, BillboardResponse
from courts.models import CourtComplex
from teams.models import Team, TeamProfile


class ManualHereLocationRetryTemplateTests(SimpleTestCase):
    """Protect the focused client-side pre-verification retry contract."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        template_path = Path(__file__).parent / "templates" / "billboard" / "billboard_list.html"
        cls.template = template_path.read_text(encoding="utf-8")
        shared_path = Path(__file__).resolve().parents[1] / "templates" / "partials" / "manual_here_script.html"
        cls.shared = shared_path.read_text(encoding="utf-8")
        cls.template = cls.template.replace('{% include "partials/manual_here_script.html" %}', cls.shared)

    def test_position_unavailable_and_timeout_retry_once_with_longer_timeout(self):
        self.assertIn("const MANUAL_HERE_INITIAL_TIMEOUT_MS=15000;", self.template)
        self.assertIn("const MANUAL_HERE_RETRY_TIMEOUT_MS=20000;", self.template)
        self.assertIn("if(firstCode!==2&&firstCode!==3) throw firstError;", self.template)
        self.assertIn(
            "requestManualHereLocation(MANUAL_HERE_RETRY_TIMEOUT_MS)",
            self.template,
        )
        self.assertIn("enableHighAccuracy:true", self.template)
        self.assertIn("maximumAge:0", self.template)

    def test_browser_codes_and_request_failures_have_distinct_paths(self):
        self.assertIn("else if(e&&e.code===1)", self.template)
        self.assertIn("else if(e&&e.code===2)", self.template)
        self.assertIn("else if(e&&e.code===3)", self.template)
        self.assertIn("pfcRequestFailure:true", self.template)
        self.assertIn("PFC obtained your location, but the check-in request", self.template)
        self.assertIn("browser error.code", self.template)
        self.assertIn("browser error.message", self.template)

    def test_successful_location_keeps_accuracy_aware_payload_fields(self):
        self.assertIn("payload.accuracy=position.coords.accuracy;", self.template)
        self.assertIn("payload.position_timestamp=position.timestamp;", self.template)
        self.assertIn("await submitManualHere(currentPosition,confirmedCourtId,manualDetails);", self.template)

    def test_manual_here_does_not_send_browsed_court_or_going_date(self):
        start = self.template.index("async function submitManualHere(")
        end = self.template.index("async function oneTapHere()", start)
        handler = self.template[start:end]
        self.assertNotIn("getPayload()", handler)
        self.assertIn("if(confirmedCourtId) {\n    if(payload.presence_scope==='all')payload.venue_id=confirmedCourtId;\n    else payload.court_id=confirmedCourtId;\n  }", handler)
        self.assertNotIn("payload.going_date", handler)
        self.assertNotIn("sel-court", handler)
        self.assertIn("manualHereSuccess(d);", handler)
        self.assertIn("clean.searchParams.set('court_id',String(d.court_id))", self.template)

    def test_arrival_planner_only_opens_on_going_intent(self):
        self.assertNotIn('id="expand-chip"', self.template)
        self.assertIn('aria-controls="expand-panel" aria-expanded="false"', self.template)
        self.assertIn("function oneTapGoingOpen(){setGoingOpen(true);}", self.template)
        self.assertIn("setGoingOpen(false);", self.template)

    def test_community_report_uses_separate_venue_selection(self):
        self.assertIn('id="community-court"', self.template)
        self.assertIn("BB.communityCourtId=d.community_presence_court_id||null", self.template)
        start = self.template.index("function _initCommunityPresence()")
        end = self.template.index("async function _loadCommunityReport", start)
        self.assertNotIn("sel-court", self.template[start:end])

    def test_successful_checkin_prevents_duplicate_taps_before_navigation(self):
        self.assertIn("manualHereState.succeeded=true;updateManualHereAvailability();", self.template)
        self.assertIn("button.disabled = !available || manualHereState.busy || manualHereState.succeeded;", self.template)


class CredentialBoundaryTests(TestCase):
    """The public search and diagnostic channels must not disclose credentials."""

    def setUp(self):
        self.team = Team.objects.create(name="Privacy Regression Team", pin="827491")
        TeamProfile.objects.update_or_create(
            team=self.team, defaults={"profile_type": "full"},
        )
        self.other = Team.objects.create(name="Privacy Regression Hidden", pin="627492")
        TeamProfile.objects.update_or_create(
            team=self.other, defaults={"profile_type": "minimal"},
        )
        self.court = CourtComplex.objects.create(
            name="Credential Regression Court", description="",
            latitude="0.000000", longitude="0.000000",
        )
        self.appointment = BillboardEntry.objects.create(
            codename="TEZ001", action_type="LOOKING_FOR_MATCH",
            court_complex=self.court, opponent_team=self.team.name,
        )

    def _respond(self, pin):
        return self.client.post(
            reverse("billboard:respond_match", args=[self.appointment.pk]),
            data=json.dumps({"team_pin": pin, "opponent_team": self.team.name}),
            content_type="application/json",
        )

    def test_public_team_search_contains_only_id_and_name(self):
        response = self.client.get(reverse("billboard:team_search_api"), {"q": "Privacy Regression"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "teams": [{"id": self.team.pk, "name": self.team.name}],
        })
        self.assertNotContains(response, self.team.pin)
        self.assertNotContains(response, self.other.pin)

    def test_invalid_and_valid_pin_do_not_print_or_log_credentials(self):
        # The legacy match-response route stores TEAM_<name> in an existing
        # six-character field. Use a valid fitting fixture here to test the
        # credential boundary independently of that separate storage defect.
        self.team.name = "Z"
        self.team.save(update_fields=["name"])
        self.appointment.opponent_team = self.team.name
        self.appointment.save(update_fields=["opponent_team"])
        wrong_pin = "918273"
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            with self.assertNoLogs("billboard.views", level="INFO"):
                bad = self._respond(wrong_pin)
                good = self._respond(self.team.pin)
        self.assertFalse(bad.json()["success"])
        self.assertTrue(good.json()["success"])
        self.appointment.refresh_from_db()
        self.assertTrue(self.appointment.is_confirmed)
        self.assertEqual(BillboardResponse.objects.filter(entry=self.appointment).count(), 1)
        for pin in (wrong_pin, self.team.pin):
            self.assertNotIn(pin, stdout.getvalue() + stderr.getvalue())
            self.assertNotContains(bad, pin)
            self.assertNotContains(good, pin)

    def test_unexpected_error_does_not_log_or_return_raw_exception(self):
        marker = "sensitive synthetic credential " + self.team.pin
        stdout, stderr = StringIO(), StringIO()
        with patch("billboard.views.Team.objects.get", side_effect=RuntimeError(marker)):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertLogs("billboard.views", level="ERROR") as captured:
                    response = self._respond(self.team.pin)
        self.assertFalse(response.json()["success"])
        output = " ".join(captured.output) + stdout.getvalue() + stderr.getvalue()
        self.assertIn("RuntimeError", output)
        self.assertNotIn(marker, output)
        self.assertNotIn(self.team.pin, output)
        self.assertNotContains(response, marker)

    def test_presence_diagnostics_preserve_clock_data_not_player_codename(self):
        code = "QZL917"
        session = self.client.session
        session["player_codename"] = code
        session["session_active"] = True
        session.save()
        requests = (
            ("billboard:api_going", {"court_id": self.court.pk, "arrival_mode": "plus30"}),
            ("billboard:api_im_here", {"latitude": 0, "longitude": 0}),
        )
        for url, payload in requests:
            with self.subTest(url=url):
                stdout, stderr = StringIO(), StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    with self.assertLogs("billboard.presence", level="INFO") as captured:
                        response = self.client.post(
                            reverse(url), data=json.dumps(payload),
                            content_type="application/json",
                        )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["ok"])
                output = " ".join(captured.output) + stdout.getvalue() + stderr.getvalue()
                self.assertIn("server_utc=", output)
                self.assertIn("court_local=", output)
                self.assertNotIn(code, output)

    def test_new_friendly_player_logging_does_not_contain_codename_or_name(self):
        from friendly_games.models import FriendlyGame, PlayerCodename

        game = FriendlyGame.objects.create(
            name="Log privacy test", match_number="8792", status="WAITING_FOR_PLAYERS",
        )
        name, code = "Synthetic Friendly Log Test", "QZG918"
        with self.assertLogs("friendly_games.views", level="INFO") as captured:
            response = self.client.post(reverse("friendly_games:join_game"), {
                "match_number": game.match_number, "team": "BLACK",
                "position": "MILIEU", "player_name": name, "codename": code,
            })
        self.assertRedirects(
            response, reverse("friendly_games:game_detail", args=[game.pk]),
            fetch_redirect_response=False,
        )
        self.assertTrue(PlayerCodename.objects.filter(codename=code).exists())
        self.assertEqual(game.players.count(), 1)
        output = " ".join(captured.output)
        self.assertIn("Created new Friendly player", output)
        self.assertNotIn(code, output)
        self.assertNotIn(name, output)


class CredentialDiagnosticTests(SimpleTestCase):
    def test_rejected_invite_socket_does_not_log_codename(self):
        from invites.consumers import InviteConsumer

        consumer = InviteConsumer()
        consumer.scope = {"url_route": {"kwargs": {"player_id": 191}}}
        consumer._get_session_codename = AsyncMock(return_value="QZW919")
        consumer._resolve_session_player_id = AsyncMock(return_value=192)
        consumer.close = AsyncMock()
        with self.assertLogs("invites.consumers", level="WARNING") as captured:
            async_to_sync(consumer.connect)()
        consumer.close.assert_awaited_once_with(code=4003)
        self.assertIn("rejected connection", " ".join(captured.output))
        self.assertNotIn("QZW919", " ".join(captured.output))

    def test_otp_delivery_error_does_not_log_email_or_message(self):
        from player_auth.views import _send_otp_email

        email, otp = "synthetic-privacy@example.invalid", "671928"
        with patch("player_auth.views.send_mail", side_effect=RuntimeError(f"{email}: {otp}")):
            with self.assertLogs("player_auth.views", level="ERROR") as captured:
                _send_otp_email(email, otp)
        output = " ".join(captured.output)
        self.assertIn("RuntimeError", output)
        self.assertNotIn(email, output)
        self.assertNotIn(otp, output)
