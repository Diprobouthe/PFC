from datetime import timedelta
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from friendly_games.models import PlayerCodename, FriendlyGame, FriendlyGameResult
from courts.models import CourtComplex
from teams.models import PlayerProfile
from practice.models import PracticeSession, Shot
from match_tracking.models import MatchTrackingSession, TrackingAuthorization, TrackingPracticeSession
from .models import LedgerTransaction, Wallet, CoachReportPurchase, HelperEvent
from .services import award_reward
from .service_pricing import expire_practice, expire_stale_practices, reserve_service, close_service
from .coach_purchases import begin_purchase, expire_pending_purchases
from .broadcast_rewards import capture_broadcast, reward_broadcast
from .integration import process_training
from .tests import make_players, balance, award


class ServicePricingTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [PlayerCodename.objects.get_or_create(player=p)[0].codename
                                   for p in (self.a, self.b, self.c)]
        for p in (self.a, self.b):
            PlayerProfile.objects.get_or_create(player=p)
        config = override_settings(
            COMMUNITY_ECONOMY_ENABLED=True, COMMUNITY_HISTORICAL_LAUNCH=False,
            COMMUNITY_SERVICE_PRICING_ENABLED=True,
            COMMUNITY_PILOT_PLAYER_IDS=f"{self.a.pk},{self.b.pk}",
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=1)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens", COMMUNITY_PRACTICE_DEPOSIT_UNITS=500,
            COMMUNITY_COACH_REPORT_UNITS=5000, COMMUNITY_BROADCAST_UNITS=1000,
            COMMUNITY_BROADCAST_MIN_SHOTS=3, COMMUNITY_PRACTICE_IDLE_HOURS=24,
        )
        config.enable()
        self.addCleanup(config.disable)
        self.login(self.ca)
        self.start_url = reverse("practice:start_session")
        self.end_url = reverse("practice:end_session")
        self.coach_url = reverse("ai_coach_report", args=[self.a.pk])

    def login(self, code, client=None):
        client = client or self.client
        session = client.session
        session["player_codename"] = code
        session["session_active"] = True
        session.save()

    def start(self, **kw):
        data = {"practice_type": "pointing", "distance": "7m", "accept_cb_deposit":500}
        data.update(kw)
        with patch("practice.views.resolve_practice_venue", return_value=(None, "unknown", [], "")):
            return self.client.post(self.start_url, json.dumps(data), content_type="application/json")

    def end(self, pk):
        return self.client.post(self.end_url, json.dumps({"session_id": str(pk)}), content_type="application/json")

    def treasury(self):
        return Wallet.objects.filter(kind="treasury").values_list("balance_units", flat=True).first() or 0

    def test_end_refunds_even_without_shots_and_no_mint(self):
        award(self.a)
        r = self.start()
        self.assertEqual(r.status_code, 200, r.content)
        pk = r.json()["session_id"]
        self.assertEqual(balance(self.a), 99500)
        self.assertNotEqual(self.start().status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.end(pk).status_code, 200)
        self.assertEqual(balance(self.a), 100000)
        self.assertNotEqual(self.end(pk).status_code, 200)
        process_training(pk)
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(self.treasury(), 0)
        self.assertFalse(LedgerTransaction.objects.filter(reason="training").exists())

    def test_insufficient_and_missing_consent_cannot_start(self):
        self.assertEqual(self.start(accept_cb_deposit=0).status_code, 400)
        self.assertEqual(self.start().status_code, 402)
        self.assertFalse(PracticeSession.objects.exists())
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_ING_and_practice_pdf_are_free(self):
        r = self.start(distance="ing", accept_cb_deposit=0)
        self.assertEqual(r.status_code, 200, r.content)
        pk = r.json()["session_id"]
        session = PracticeSession.objects.get(pk=pk)
        Shot.objects.create(session=session, outcome="perfect")
        self.assertEqual(self.end(pk).status_code, 200)
        r = self.client.get(reverse("practice:session_summary_pdf", args=[pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_abandoned_deposit_only_settles_once(self):
        award(self.a)
        r = self.start()
        self.assertEqual(r.status_code, 200)
        pk = r.json()["session_id"]
        PracticeSession.objects.filter(pk=pk).update(started_at=timezone.now()-timedelta(hours=25))
        self.assertEqual(expire_stale_practices(), 1)
        self.assertFalse(expire_practice(pk))
        self.assertEqual(self.treasury(), 500)
        self.assertEqual(balance(self.a), 99500)
        self.assertFalse(PracticeSession.objects.get(pk=pk).is_active)

    def test_recent_shot_prevents_expiry(self):
        award(self.a)
        pk = self.start().json()["session_id"]
        session = PracticeSession.objects.get(pk=pk)
        PracticeSession.objects.filter(pk=pk).update(started_at=timezone.now()-timedelta(hours=25))
        Shot.objects.create(session=session, outcome="perfect")
        self.assertFalse(expire_practice(pk))
        self.assertEqual(expire_stale_practices(), 0)
        self.assertEqual(self.end(pk).status_code, 200)
        self.assertEqual(balance(self.a), 100000)

    def test_deposit_mutations_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.login(self.ca, client)
        r = client.post(self.start_url, json.dumps({"accept_cb_deposit":500}), content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def coach_data(self, request_id=None):
        return dict(request_id=request_id or uuid.uuid4(), price_units=5000, confirm="yes")

    @patch("teams.coach_report_http.render_report")
    def test_coach_get_does_not_render_and_insufficient_funds_block(self, render):
        self.assertEqual(self.client.get(self.coach_url).status_code, 200)
        self.assertEqual(self.client.post(self.coach_url, self.coach_data()).status_code, 402)
        render.assert_not_called()
        self.assertFalse(CoachReportPurchase.objects.exists())

    @patch("teams.coach_report_http.render_report")
    def test_paid_report_success_replay_private_download(self, render):
        award(self.a)
        response = HttpResponse(b"%PDF-1.4 synthetic", content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="test.pdf"'
        render.return_value = response
        data = self.coach_data()
        self.assertEqual(self.client.post(self.coach_url, data).status_code, 200)
        self.assertEqual(self.client.post(self.coach_url, data).content, response.content)
        self.assertEqual(self.client.get(self.coach_url, {"report":data["request_id"]}).content, response.content)
        render.assert_called_once()
        self.assertEqual(balance(self.a), 95000)
        self.assertEqual(self.treasury(), 5000)
        self.login(self.cb)
        self.assertEqual(self.client.get(self.coach_url, {"report":data["request_id"]}).status_code, 403)

    @patch("teams.coach_report_http.render_report")
    def test_coach_failure_refunds_and_stale_reservation_recovers(self, render):
        award(self.a)
        render.return_value = HttpResponse(status=503)
        self.assertEqual(self.client.post(self.coach_url, self.coach_data()).status_code, 503)
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(self.treasury(), 0)
        row, created = begin_purchase(self.a.pk, uuid.uuid4(), 5000)
        self.assertTrue(created)
        self.assertEqual(balance(self.a), 95000)
        CoachReportPurchase.objects.filter(pk=row.pk).update(created_at=timezone.now()-timedelta(minutes=6))
        self.assertEqual(expire_pending_purchases(), 1)
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(expire_pending_purchases(), 0)

    def test_broadcast_reward_actual_operator_not_private_subject_and_once(self):
        venue = CourtComplex.objects.create(name="Physical", latitude=37.99, longitude=23.73)
        game = FriendlyGame.objects.create(name="Reward test", status="ACTIVE",
            court_complex=venue, started_at=timezone.now()-timedelta(minutes=20))
        track = MatchTrackingSession.objects.create(match_type="game", match_pk=game.pk)
        auth = TrackingAuthorization.objects.create(tracking_session=track, player=self.a, codename=self.ca)
        session = PracticeSession.objects.create(player_codename=self.ca, practice_type="pointing", distance="ing")
        TrackingPracticeSession.objects.create(tracking_session=track, player=self.a, practice_session=session, practice_type="pointing")
        request = SimpleNamespace(session={"player_codename":self.cb, "session_active":True})
        shot = Shot.objects.create(session=session, outcome="perfect")
        capture_broadcast(request, "game", game.pk, auth, shot)
        self.assertFalse(HelperEvent.objects.exists())
        auth.broadcast_permitted = True
        auth.save(update_fields=["broadcast_permitted"])
        for i in range(3):
            shot = Shot.objects.create(session=session, outcome="perfect")
            capture_broadcast(request, "game", game.pk, auth, shot)
        reward_broadcast("game", game.pk)
        self.assertFalse(Wallet.objects.exists())
        result = FriendlyGameResult.objects.create(game=game, submitted_by_team="BLACK",
            validated_by_team="WHITE", validation_action="agree", submitter_verified=True,
            validator_verified=True, submitter_codename=self.ca, validator_codename=self.cb)
        FriendlyGame.objects.filter(pk=game.pk).update(status="COMPLETED", validation_status="FULLY_VALIDATED")
        virtual = CourtComplex.objects.create(name="Virtual Courts")
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=virtual)
        reward_broadcast("game", game.pk)
        self.assertFalse(Wallet.objects.exists())
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=venue,
            started_at=result.submitted_at-timedelta(seconds=899))
        reward_broadcast("game", game.pk)
        self.assertFalse(Wallet.objects.exists())
        FriendlyGame.objects.filter(pk=game.pk).update(
            started_at=result.submitted_at-timedelta(minutes=15))
        reward_broadcast("game", game.pk)
        reward_broadcast("game", game.pk)
        self.assertEqual(balance(self.b), 1000)
        self.assertFalse(Wallet.objects.filter(player=self.a).exists())
        self.assertEqual(LedgerTransaction.objects.filter(reason="match_broadcast").count(), 1)
