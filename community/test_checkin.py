from datetime import timedelta
from unittest.mock import patch
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from courts.models import Court, CourtComplex
from billboard.models import BillboardEntry
from friendly_games.models import PlayerCodename
from teams.models import Player
from tournaments.models import Tournament, TournamentCourt, MeleePlayer, Stage
from tournaments.registration_services import register_melee_player_for_tournament
from .models import TournamentCheckIn, TournamentCheckInRecord, LedgerTransaction
from .checkin_services import (request_checkin, confirm_from_billboard, mark_registration, roster,
                              prepare_checked_roster, close_checked_roster)
from .entry_services import create_entry_plan, entry_escrow
from .services import EconomyError
from .test_market import MarketFixture
from .tests import award, balance


class TournamentCheckInTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        now = timezone.now()
        self.t = Tournament.objects.create(name="Check-in test", format="multi_stage",
            is_melee=True, melee_format="doublets", shuffle_players_after_round=True,
            start_date=now+timedelta(hours=1), end_date=now+timedelta(hours=4))
        Stage.objects.create(tournament=self.t, stage_number=1, format="swiss",
                             num_qualifiers=1, num_rounds_in_stage=1)
        self.players = [self.a, self.b, self.c] + [
            Player.objects.create(name=f"Extra {i}", team=self.a.team) for i in range(2)]
        self.regs = [MeleePlayer.objects.create(tournament=self.t, player=p) for p in self.players]
        self.venue = CourtComplex.objects.create(name='Physical test venue', description='Test', latitude=38, longitude=23.7)
        court = Court.objects.create(number=89211, is_available=True)
        self.venue.courts.add(court)
        TournamentCourt.objects.create(tournament=self.t, court=court)

    def presence(self, player, venue=None, verification='normal_radius', active=True, source='manual'):
        code = PlayerCodename.objects.get_or_create(player=player)[0].codename
        return BillboardEntry.objects.create(codename=code, court_complex=venue or self.venue,
            action_type='AT_COURTS', is_active=active, location_verification=verification,
            presence_source=source)

    def manual(self, player):
        reg = self.t.melee_players.get(player=player)
        return mark_registration(tournament_id=self.t.pk, registration_id=reg.pk,
                                 status='manual', operator_player_id=self.a.pk)

    def login(self, code, manager=False):
        session = self.client.session
        session["player_codename"] = code
        if manager:
            session["simple_tournament_info"] = {"tournament_id": self.t.pk}
        session.save()

    def open(self):
        with patch("pfc_events.push_notifications.notify_tournament_checkin"):
            return request_checkin(self.t.pk)

    def test_request_notifies_registered_only_and_does_not_reset(self):
        self.assertIsNone(prepare_checked_roster(self.t))
        with patch("pfc_events.push_notifications.notify_tournament_checkin") as notify:
            checkin = request_checkin(self.t.pk)
            request_checkin(self.t.pk)
        notify.assert_called_once()
        self.assertEqual(set(notify.call_args.args[1]), {p.pk for p in self.players})
        self.assertEqual(checkin.records.count(), 5)
        self.assertEqual(MeleePlayer.objects.filter(tournament=self.t).count(), 5)
        with self.assertRaises(EconomyError):
            self.t.generate_melee_teams()

    def test_manual_exception_and_explicit_absent_only(self):
        checkin = self.open()
        for p in self.players[:3]:
            self.manual(p)
        mark_registration(tournament_id=self.t.pk, registration_id=self.regs[3].pk,
                          status="manual", operator_player_id=self.a.pk)
        with self.assertRaises(EconomyError):
            with transaction.atomic():
                prepare_checked_roster(self.t)
        self.assertEqual(self.t.melee_players.count(), 5)
        mark_registration(tournament_id=self.t.pk, registration_id=self.regs[4].pk,
                          status="absent", operator_player_id=self.a.pk)
        with transaction.atomic():
            prepared = prepare_checked_roster(self.t)
            close_checked_roster(prepared)
        self.assertEqual(set(self.t.melee_players.values_list("player_id", flat=True)),
                         {p.pk for p in self.players[:4]})
        checkin.refresh_from_db()
        self.assertIsNotNone(checkin.closed_at)
        self.assertEqual(checkin.records.get(player=self.players[4]).status, "absent")
        self.assertFalse(LedgerTransaction.objects.exists())

    def test_late_registration_is_pending_and_cannot_inherit_another_checkin(self):
        checkin = self.open()
        for p in self.players:
            self.manual(p)
        self.regs[0].delete()
        new, _, _ = register_melee_player_for_tournament(tournament=self.t, player=self.a)
        self.assertNotEqual(new.pk, self.regs[0].pk)
        self.assertEqual(next(row["status"] for row in roster(checkin)
                              if row["registration"].pk == new.pk), "pending")
        with self.assertRaises(EconomyError):
            self.t.generate_melee_teams()

    def test_existing_verified_presence_skips_notification(self):
        old = self.presence(self.a)
        self.presence(self.b, verification='')
        self.presence(self.c, active=False)
        self.presence(self.players[3], source='tournament_match')
        other = CourtComplex.objects.create(name='Other courts', latitude=40, longitude=24)
        self.presence(self.players[4], venue=other)
        with patch("pfc_events.push_notifications.notify_tournament_checkin") as notify:
            checkin = request_checkin(self.t.pk)
        self.assertEqual(set(notify.call_args.args[1]), {p.pk for p in self.players[1:]})
        row = checkin.records.get(player=self.a)
        self.assertEqual(row.status, 'gps')
        self.assertEqual(row.gps_confirmed_at, old.created_at)

    def test_shared_im_here_api_confirms_same_venue_only(self):
        self.open()
        self.login(self.cb)
        url = reverse('billboard:api_im_here')
        response = self.client.post(url, {'latitude': 40, 'longitude': 23.7, 'accuracy': 5},
                                    content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(TournamentCheckInRecord.objects.get(player=self.b).status, 'pending')
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {'latitude': 38, 'longitude': 23.7, 'accuracy': 5,
                                             'is_anonymous': True}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        row = TournamentCheckInRecord.objects.get(player=self.b)
        self.assertEqual(row.status, 'gps')
        self.assertIsNotNone(row.gps_confirmed_at)
        self.assertTrue(BillboardEntry.objects.get(pk=response.json()['entry_id']).is_anonymous)

    def test_http_permissions_and_private_pending_fallback(self):
        manage = reverse("tournament_checkin_manage", args=[self.t.pk])
        opening = reverse("tournament_checkin_open", args=[self.t.pk])
        self.login(self.cb)
        self.assertEqual(self.client.post(opening).status_code, 404)
        self.assertFalse(TournamentCheckIn.objects.exists())
        self.login(self.ca, manager=True)
        with patch("pfc_events.push_notifications.notify_tournament_checkin"):
            self.assertRedirects(self.client.post(opening), manage, fetch_redirect_response=False)
        self.assertContains(self.client.get(manage), "Confirm &amp; Start")
        session = self.client.session
        session.pop("simple_tournament_info", None)
        session["player_codename"] = self.cb
        session.save()
        self.assertEqual(self.client.get(manage).status_code, 404)
        self.assertEqual(self.client.post(manage, {"status": "absent", "registration_id": self.regs[0].pk}).status_code, 404)
        pending = reverse("tournament_checkin_pending")
        self.assertEqual(self.client.get(pending).json()["pending"][0]["id"], self.t.pk)
        self.assertEqual(self.client.post(reverse("tournament_checkin_player", args=[self.t.pk]),
                         {"method": "self", "player_id": self.a.pk}).status_code, 405)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("billboard:api_im_here"),
                {"latitude": 38, "longitude": 23.7, "accuracy": 5, "player_id": self.a.pk},
                content_type="application/json")
        self.assertEqual(self.client.get(pending).json()["pending"], [])
        self.assertEqual(TournamentCheckInRecord.objects.get(player=self.b).status, "gps")
        self.assertEqual(TournamentCheckInRecord.objects.get(player=self.a).status, "pending")

    def test_paid_absent_is_refunded_not_penalized(self):
        # The attendance record must not silently introduce a financial penalty.
        self.t.melee_players.all().delete()
        # All registered players must be eligible to pay.
        from django.test import override_settings
        with override_settings(COMMUNITY_PILOT_PLAYER_IDS=",".join(str(p.pk) for p in self.players)):
            plan = create_entry_plan(tournament=self.t, actor_id=self.a.pk, fee_units=2000)
            for p in self.players:
                award(p)
                register_melee_player_for_tournament(tournament=self.t, player=p,
                    entry_actor_id=p.pk, confirmed_entry_units=2000)
            checkin = self.open()
            for p in self.players[:4]:
                self.manual(p)
            absent = self.t.melee_players.get(player=self.players[4])
            mark_registration(tournament_id=self.t.pk, registration_id=absent.pk,
                              status="absent", operator_player_id=self.a.pk)
            with transaction.atomic():
                close_checked_roster(prepare_checked_roster(self.t))
            self.assertEqual(balance(self.players[4]), 100000)
            self.assertEqual(entry_escrow(plan).balance_units, 8000)
            self.assertEqual(checkin.records.get(player=self.players[4]).status, "absent")


    def test_gps_lock_cannot_be_overridden_by_organizer(self):
        self.open()
        reg = self.regs[1]
        mark_registration(tournament_id=self.t.pk, registration_id=reg.pk,
                          status="absent", operator_player_id=self.a.pk)
        confirm_from_billboard(self.presence(self.b).pk)
        row = TournamentCheckInRecord.objects.get(player=self.b)
        self.assertEqual(row.status, "gps")
        for status in ("absent", "pending", "manual"):
            with self.assertRaises(EconomyError):
                mark_registration(tournament_id=self.t.pk, registration_id=reg.pk,
                                  status=status, operator_player_id=self.a.pk)
        with self.assertRaises(EconomyError):
            with transaction.atomic():
                reg.delete()
        row.refresh_from_db()
        self.assertEqual(row.status, "gps")
        self.assertTrue(MeleePlayer.objects.filter(pk=self.regs[1].pk).exists())

    def test_unverified_presence_does_not_override_absence(self):
        self.open()
        row = mark_registration(tournament_id=self.t.pk, registration_id=self.regs[1].pk,
                                status="absent", operator_player_id=self.a.pk)
        confirm_from_billboard(self.presence(self.b, verification="").pk)
        row.refresh_from_db()
        self.assertEqual(row.status, "absent")
        self.assertIsNone(row.gps_confirmed_at)
