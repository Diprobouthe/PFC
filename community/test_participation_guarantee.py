from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch

from tournaments.models import Tournament
from tournaments.registration_services import register_melee_player_for_tournament
from .checkin_services import (prepare_checked_roster, close_checked_roster,
                               confirm_from_billboard, mark_registration)
from .entry_services import (create_entry_plan, entry_escrow, verify_paid_roster,
                             withdraw_guarantee, cancel_paid_event, settle_entries)
from .models import LedgerTransaction, TournamentEntryPlan
from .services import EconomyError, treasury_wallet
from . import test_checkin
from . import test_entry_fees
from .test_market import MarketFixture
from .tests import award, balance


class GuaranteeTests(MarketFixture, TestCase):
    presence = test_checkin.TournamentCheckInTests.presence
    manual = test_checkin.TournamentCheckInTests.manual
    open = test_checkin.TournamentCheckInTests.open
    def setUp(self):
        test_checkin.TournamentCheckInTests.setUp(self)
        self.t.melee_players.all().delete()
        self.settings_override = override_settings(
            COMMUNITY_PILOT_PLAYER_IDS=",".join(str(p.pk) for p in self.players))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.plan = create_entry_plan(tournament=self.t, actor_id=self.a.pk,
                                      fee_units=6000, guarantee=True)
        for player in self.players:
            award(player)

    def enroll(self, player):
        return register_melee_player_for_tournament(tournament=self.t, player=player,
                    entry_actor_id=player.pk, confirmed_entry_units=6000)[0]

    def ready_roster(self):
        for player in self.players:
            self.enroll(player)
        checkin = self.open()
        for player in self.players[:4]:
            self.manual(player)
        self.t.start_date = timezone.now() - timedelta(seconds=1)
        self.t.save(update_fields=["start_date"])
        absent = self.t.melee_players.get(player=self.players[4])
        mark_registration(tournament_id=self.t.pk, registration_id=absent.pk,
                          status="absent", operator_player_id=self.a.pk)
        with transaction.atomic():
            verify_paid_roster(self.t)
            close_checked_roster(prepare_checked_roster(self.t))
        return checkin

    def test_registration_shows_one_guarantee_card_not_entry_fee(self):
        from django.utils.translation import override
        session = self.client.session
        session["player_codename"] = self.cb
        session.save()
        with override("en"):
            response = self.client.get(reverse("tournament_register_melee", args=[self.t.pk]))
            self.assertContains(response, 'data-participation-mode="guarantee"', count=1)
            self.assertContains(response, "Participation Guarantee:", count=1)
            self.assertNotContains(response, "Entry fee:")
            self.assertNotContains(response, 'data-participation-mode="fee"')
            self.assertContains(response, "Community Treasury after completion")
            self.assertContains(response, "confirmed_entry_units")
        self.assertFalse(self.plan.payments.exists())

    def test_guarantee_requires_consent_and_funds(self):
        from tournaments.registration_services import TournamentRegistrationEligibilityError
        for units in (None, 500, 101000):
            with self.assertRaises(TournamentRegistrationEligibilityError):
                register_melee_player_for_tournament(tournament=self.t, player=self.b,
                    entry_actor_id=self.b.pk, confirmed_entry_units=units)
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(self.t.melee_players.exists())
        self.assertFalse(self.plan.payments.exists())

    def test_guarantee_amount_and_gps_release_are_idempotent(self):
        self.assertEqual(self.plan.fee_units, 6000)
        self.assertTrue(self.plan.is_guarantee)
        self.assertEqual(self.plan.beneficiary_id, treasury_wallet().pk)
        self.enroll(self.b)
        self.enroll(self.b)
        self.assertEqual(balance(self.b), 94000)
        with self.assertRaises(EconomyError):
            verify_paid_roster(self.t)
        self.open()
        presence = self.presence(self.b)
        confirm_from_billboard(presence.pk)
        confirm_from_billboard(presence.pk)
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(self.plan.payments.get().status, "refunded")
        self.assertEqual(entry_escrow(self.plan).balance_units, 0)
        verify_paid_roster(self.t)

    def test_guarantee_early_withdrawal_and_unresolved_checkin(self):
        self.enroll(self.b)
        self.open()
        with self.assertRaises(EconomyError):
            with transaction.atomic():
                prepare_checked_roster(self.t)
        self.assertEqual(balance(self.b), 94000)
        withdraw_guarantee(self.t.pk, self.b.pk)
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(self.t.melee_players.exists())
        self.enroll(self.b)
        self.assertEqual(balance(self.b), 94000)
        cancel_paid_event(tournament_id=self.t.pk, actor_id=self.a.pk)
        self.assertEqual(balance(self.b), 100000)

    def test_guarantee_absence_only_and_treasury_settlement(self):
        treasury_before = treasury_wallet().balance_units
        self.ready_roster()
        for player in self.players[:4]:
            self.assertEqual(balance(player), 100000)
        missing = self.players[4]
        self.assertEqual(balance(missing), 94000)
        self.assertEqual(self.plan.payments.get(player=missing).status, "absent")
        self.assertEqual(entry_escrow(self.plan).balance_units, 6000)
        self.assertEqual(treasury_wallet().balance_units, treasury_before)
        Tournament.objects.filter(pk=self.t.pk).update(automation_status="completed")
        with patch("tournaments.player_history._is_finalized_for_history", return_value=True):
            settle_entries(self.t.pk)
            settle_entries(self.t.pk)
        self.assertEqual(treasury_wallet().balance_units, treasury_before + 6000)
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(entry_escrow(self.plan).balance_units, 0)
        self.assertEqual(self.plan.payments.get(player=missing).status, "forfeited")
        self.assertEqual(LedgerTransaction.objects.filter(reason="tournament_guarantee_forfeit").count(), 1)

    def test_guarantee_cancel_after_roster_returns_absent_reserve(self):
        treasury_before = treasury_wallet().balance_units
        self.ready_roster()
        cancel_paid_event(tournament_id=self.t.pk, actor_id=self.a.pk)
        for player in self.players:
            self.assertEqual(balance(player), 100000)
        self.assertEqual(treasury_wallet().balance_units, treasury_before)
        self.assertEqual(entry_escrow(self.plan).balance_units, 0)
        self.assertFalse(LedgerTransaction.objects.filter(reason="tournament_guarantee_forfeit").exists())

    def test_guarantee_cannot_forfeit_before_scheduled_start(self):
        for player in self.players:
            self.enroll(player)
        self.open()
        for player in self.players[:4]:
            self.manual(player)
        reg = self.t.melee_players.get(player=self.players[4])
        mark_registration(tournament_id=self.t.pk, registration_id=reg.pk,
                          status="absent", operator_player_id=self.a.pk)
        with self.assertRaises(EconomyError):
            with transaction.atomic():
                prepare_checked_roster(self.t)
        self.assertEqual(entry_escrow(self.plan).balance_units, 30000)
        self.assertEqual(self.t.melee_players.count(), 5)

    def test_guarantee_early_withdrawal_even_if_absence_marked_prematurely(self):
        reg = self.enroll(self.b)
        self.open()
        mark_registration(tournament_id=self.t.pk, registration_id=reg.pk,
                          status="absent", operator_player_id=self.a.pk)
        withdraw_guarantee(self.t.pk, self.b.pk)
        self.assertEqual(balance(self.b), 100000)


class GuaranteeCreatorTests(MarketFixture, TestCase):
    setUp = test_entry_fees.EntryCreatorTests.setUp
    def test_variable_guarantee_creator_and_no_fee_combination(self):
        url = reverse("create_simple_tournament")
        self.client.post(url, {**self.data, "prize_funding": "free",
            "participation_guarantee": "6", "entry_fee": "2"})
        self.assertFalse(TournamentEntryPlan.objects.exists())
        self.assertRedirects(self.client.post(url, {**self.data, "prize_funding": "free",
             "participation_guarantee": "6"}), reverse("simple_creator_success"),
             fetch_redirect_response=False)
        plan = TournamentEntryPlan.objects.get()
        self.assertTrue(plan.is_guarantee)
        self.assertEqual(plan.fee_units, 6000)
        self.assertEqual(plan.beneficiary_id, treasury_wallet().pk)
        self.assertFalse(plan.payments.exists())
