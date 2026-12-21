from datetime import timedelta
import uuid
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from matches.models import Match, MatchPlayer, MatchLifecycleTransition
from teams.models import Team, PlayerProfile
from tournaments.models import Tournament, Stage, Round, MeleePlayer
from tournaments.partnership_models import MeleePlayerStats
from tournaments.registration_services import (
    register_melee_player_for_tournament, TournamentRegistrationEligibilityError)
from tournaments.player_history import record_finalized_tournament_history
from .models import TournamentEntryPlan, TournamentEntryPayment, LedgerTransaction, Wallet
from .entry_services import (create_entry_plan, entry_escrow, settle_entries,
                             cancel_paid_event, verify_paid_roster)
from .services import EconomyError, reverse_transaction
from .prize_services import reserve_prize, prize_escrow
from .treasury_services import contribute_player
from .market_services import treasury_summary
from .test_market import MarketFixture
from .tests import award, balance


class EntryFeeTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        now = timezone.now()
        self.t = Tournament.objects.create(id=2200, name="Paid entry fixture",
            format="multi_stage", is_melee=True, melee_format="tete_a_tete",
            has_tete_a_tete=True, shuffle_players_after_round=True,
            start_date=now+timedelta(hours=1), end_date=now+timedelta(hours=4))
        self.stage = Stage.objects.create(tournament=self.t, stage_number=1,
            format="swiss", num_qualifiers=1, num_rounds_in_stage=1)
        award(self.a)
        award(self.b)
        self.plan = create_entry_plan(tournament=self.t, actor_id=self.a.pk, fee_units=2000)

    def join(self, player, units=2000, actor=None):
        return register_melee_player_for_tournament(tournament=self.t, player=player,
            entry_actor_id=(actor or player).pk, confirmed_entry_units=units)

    def login(self, code):
        session = self.client.session
        session["player_codename"] = code
        session.save()

    def test_paid_registration_is_atomic_idempotent_and_requires_consent(self):
        for args in ({"units": None}, {"units": 1}, {"actor": self.a}):
            with self.assertRaises(TournamentRegistrationEligibilityError):
                self.join(self.b, **args)
        with self.assertRaises(TournamentRegistrationEligibilityError):
            self.join(self.c)  # no funds
        self.assertEqual(MeleePlayer.objects.count(), 0)
        self.assertEqual(TournamentEntryPayment.objects.count(), 0)
        self.assertEqual(balance(self.b), 100000)
        row, created, _ = self.join(self.b)
        self.assertTrue(created)
        self.assertEqual(self.join(self.b)[0].pk, row.pk)
        self.assertFalse(self.join(self.b)[1])
        self.assertEqual(balance(self.b), 98000)
        self.assertEqual(balance(self.a), 100000)
        self.assertEqual(entry_escrow(self.plan).balance_units, 2000)
        self.assertEqual(TournamentEntryPayment.objects.count(), 1)
        debit = LedgerTransaction.objects.get(reason="tournament_entry_fee")
        with self.assertRaises(EconomyError):
            reverse_transaction(transaction_id=debit.pk, reason="invalid")

    def test_registration_shows_one_fee_card_not_guarantee(self):
        from django.utils.translation import override
        self.login(self.cb)
        with override("en"):
            response = self.client.get(reverse("tournament_register_melee", args=[self.t.pk]))
            self.assertContains(response, 'data-participation-mode="fee"', count=1)
            self.assertContains(response, "Entry fee:", count=1)
            self.assertNotContains(response, "Participation Guarantee:")
            self.assertNotContains(response, 'data-participation-mode="guarantee"')
            self.assertContains(response, "confirmed_entry_units")
        self.assertFalse(self.plan.payments.exists())

    def test_legacy_and_qr_routes_cannot_charge_other_wallet(self):
        self.login(self.cb)
        url = reverse("tournament_register_melee", args=[self.t.pk])
        response = self.client.get(url)
        self.assertContains(response, "Join")
        self.assertContains(response, "confirmed_entry_units")
        self.assertNotContains(response, 'id="mrQrBtn"')
        qr_url = reverse("tournament_melee_qr_resolve", args=[self.t.pk])
        self.assertEqual(self.client.post(qr_url, {}, content_type="application/json").status_code, 403)
        session = self.client.session
        session["qr_resolved_melee_player_id"] = self.a.pk
        session.save()
        self.client.post(url, {"confirmed_entry_units": "2000"})
        self.assertFalse(MeleePlayer.objects.exists())
        self.client.post(url, {})
        self.assertFalse(MeleePlayer.objects.exists())
        self.client.post(url, {"confirmed_entry_units": "2000"})
        self.assertTrue(MeleePlayer.objects.filter(tournament=self.t, player=self.b).exists())
        self.assertEqual(balance(self.b), 98000)
        self.assertEqual(balance(self.a), 100000)

    def test_remove_before_start_refunds_and_rejoin_charges_once(self):
        row, _, _ = self.join(self.b)
        row.delete()
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(self.plan.payments.get().status, "refunded")
        row, _, _ = self.join(self.b)
        self.assertEqual(balance(self.b), 98000)
        self.assertEqual(self.plan.payments.count(), 2)
        self.assertEqual(self.plan.payments.filter(status="held").count(), 1)
        verify_paid_roster(self.t)
        Tournament.objects.filter(pk=self.t.pk).update(melee_teams_generated=True)
        with self.assertRaises(EconomyError):
            row.delete()

    def test_unpaid_roster_cannot_start(self):
        MeleePlayer.objects.create(tournament=self.t, player=self.c)
        with self.assertRaises(EconomyError):
            self.t.generate_melee_teams()

    def test_cancel_refunds_every_payment_without_minting(self):
        self.join(self.b)
        with self.assertRaises(EconomyError):
            cancel_paid_event(tournament_id=self.t.pk, actor_id=self.b.pk)
        cancel_paid_event(tournament_id=self.t.pk, actor_id=self.a.pk)
        cancel_paid_event(tournament_id=self.t.pk, actor_id=self.a.pk)
        self.t.refresh_from_db()
        self.plan.refresh_from_db()
        self.assertTrue(self.t.is_archived)
        self.assertFalse(self.t.is_active)
        self.assertEqual(self.plan.status, "cancelled")
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(entry_escrow(self.plan).balance_units, 0)
        self.assertEqual(treasury_summary()["outstanding"], 200000)

    def test_final_callback_settles_only_played_and_refunds_waitlist(self):
        award(self.c)
        for player in (self.a, self.b, self.c):
            self.join(player)
        self.assertIsNone(settle_entries(self.t.pk))
        team1 = Team.objects.create(name="Paid temp one", is_tournament_temp=True)
        team2 = Team.objects.create(name="Paid temp two", is_tournament_temp=True)
        rnd = Round.objects.create(tournament=self.t, stage=self.stage, number=1,
                                   number_in_stage=1, is_complete=True)
        match = Match.objects.create(tournament=self.t, stage=self.stage, round=rnd,
            team1=team1, team2=team2, status="pending")
        Match.objects.filter(pk=match.pk).update(status="completed", team1_score=13,
            team2_score=4, winner=team1, loser=team2)
        for player, team, delta, wins, points in (
                (self.a, team1, 5, 1, 13), (self.b, team2, -5, 0, 4)):
            profile, _ = PlayerProfile.objects.get_or_create(player=player)
            profile.value = 100+delta
            profile.rating_history = [{"match_id": match.pk, "change": delta}]
            profile.save()
            MatchPlayer.objects.create(match=match, player=player, team=team)
            MeleePlayerStats.objects.create(tournament=self.t, player=player,
                starting_rating=100, matches_played=1, wins=wins, losses=1-wins,
                points_scored=points, points_against=4 if wins else 13,
                best_performance=wins)
        MatchLifecycleTransition.objects.create(tournament=self.t, match=match,
            status=MatchLifecycleTransition.COMPLETED)
        Tournament.objects.filter(pk=self.t.pk).update(automation_status="completed",
                                                        is_active=False, is_archived=True)
        self.t.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            record_finalized_tournament_history(self.t, include_melee_awards=True)
        settle_entries(self.t.pk)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, "settled")
        self.assertEqual(self.plan.settled_units, 4000)
        self.assertEqual(balance(self.a), 102000)
        self.assertEqual(balance(self.b), 98000)
        self.assertEqual(balance(self.c), 100000)
        self.assertEqual(entry_escrow(self.plan).balance_units, 0)
        self.assertEqual(treasury_summary()["outstanding"], 300000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="tournament_entry_revenue").count(), 2)

    def test_fee_and_prize_cancellation_restore_both_escrows(self):
        # A separate new funded event; creation order is prize then fee.
        t = Tournament.objects.create(name="Community event", format="multi_stage",
            is_melee=True, shuffle_players_after_round=True, start_date=self.t.start_date,
            end_date=self.t.end_date)
        contribute_player(player_id=self.a.pk, contribution_id=uuid.uuid4(), units=30000)
        prize = reserve_prize(tournament=t, actor_id=self.a.pk, funding="treasury",
                              pool_units=30000)
        plan = create_entry_plan(tournament=t, actor_id=self.a.pk, fee_units=2000,
                                 treasury_funded=True)
        self.assertEqual(plan.beneficiary.kind, Wallet.Kind.TREASURY)
        register_melee_player_for_tournament(tournament=t, player=self.b,
            entry_actor_id=self.b.pk, confirmed_entry_units=2000)
        cancel_paid_event(tournament_id=t.pk, actor_id=self.a.pk)
        self.assertEqual(treasury_summary()["available"], 30000)
        self.assertEqual(prize_escrow(prize).balance_units, 0)
        self.assertEqual(entry_escrow(plan).balance_units, 0)
        self.assertEqual(balance(self.b), 100000)


class EntryCreatorTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        from courts.models import Court, CourtComplex
        from simple_creator.models import TournamentScenario
        venue = CourtComplex.objects.create(name="PFC Virtual Courts", description="Test")
        venue.courts.add(Court.objects.create(number=89202, is_available=True))
        self.scenario = TournamentScenario.objects.create(
            name="paid-sm-test", display_name="Paid test Mêlée", description="Test",
            default_court_complex=venue, scenario_mode="super_melee", tournament_type="swiss",
            num_rounds=3, draft_type="random", is_free=True, requires_voucher=False,
            max_courts=1, recommended_courts=1)
        self.data = {"scenario": self.scenario.name, "format": "doubles", "num_courts": "1"}
        session = self.client.session
        session["player_codename"] = self.cb
        session.save()

    def test_create_fee_only_and_free_unchanged(self):
        url = reverse("create_simple_tournament")
        self.assertRedirects(self.client.post(url, {**self.data, "entry_fee": "0"}),
                             reverse("simple_creator_success"), fetch_redirect_response=False)
        self.assertFalse(TournamentEntryPlan.objects.exists())
        self.assertFalse(Wallet.objects.exists())
        self.assertRedirects(self.client.post(url, {**self.data, "entry_fee": "2",
            "prize_funding": "free"}), reverse("simple_creator_success"),
            fetch_redirect_response=False)
        plan = TournamentEntryPlan.objects.get()
        self.assertEqual(plan.fee_units, 2000)
        self.assertEqual(plan.beneficiary.player_id, self.b.pk)
        self.assertEqual(plan.tournament.registration_type, "free")
        self.assertEqual(plan.tournament.melee_players.count(), 0)


    def test_fee_and_prize_creation_reserves_only_prize_budget(self):
        award(self.b)
        url = reverse("create_simple_tournament")
        self.assertRedirects(self.client.post(url, {**self.data, "entry_fee": "2",
            "prize_funding": "wallet", "prize_pool": "30"}),
            reverse("simple_creator_success"), fetch_redirect_response=False)
        plan = TournamentEntryPlan.objects.get()
        prize = plan.tournament.community_prize_plan
        self.assertEqual(plan.fee_units, 2000)
        self.assertEqual(prize.pool_units, 30000)
        self.assertEqual(balance(self.b), 70000)
        self.assertEqual(prize_escrow(prize).balance_units, 30000)
        self.assertFalse(plan.payments.exists())
