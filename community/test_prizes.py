import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from django.test import TestCase, SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from tournaments.models import Tournament, Stage, Round, PlayerTournamentHistory
from tournaments.partnership_models import MeleePlayerStats
from matches.models import Match, MatchPlayer, MatchLifecycleTransition
from teams.models import Team, PlayerProfile
from .models import LedgerTransaction, Wallet, Sponsor, MarketOrder, TournamentPrizePlan
from .market_services import treasury_summary, close_order, burn_credits
from .market_redemption import issue_collection_token, redeem_partner_collection
from .partner_access import configure_access
from .prize_policy import allocate, melee_weights, team_distribution
from .prize_services import reserve_prize, settle_prize, cancel_prize, prize_escrow
from .services import EconomyError, InsufficientFunds
from .treasury_services import contribute_player
from .test_market import MarketFixture
from .tests import award, balance


class PrizePolicyTests(SimpleTestCase):
    def test_exact_budget_and_ties(self):
        self.assertEqual(allocate(7, {1: 3, 2: 2, 3: 1}), {1: 4, 2: 2, 3: 1})
        self.assertEqual(sum(allocate(1001, {1: 25, 2: 7, 3: 1}).values()), 1001)
        self.assertEqual(team_distribution(6000, {1: [(10, [1, 2])],
            2: [(20, [3, 4])], 3: [(30, [5]), (40, [6])]}),
            {1: 1500, 2: 1500, 3: 1000, 4: 1000, 5: 500, 6: 500})
        self.assertEqual(team_distribution(6000, {1: [(10, [1])], 2: [(20, [2])]}),
            {1: 3000, 2: 2000})

    def test_melee_weights_use_all_earned_distinctions_and_cap_streak(self):
        histories = {pid: SimpleNamespace(melee_final_rank=rank)
                     for pid, rank in ((1, 1), (2, 2), (3, 3))}
        stats = [
            SimpleNamespace(player_id=1, best_performance=10, matches_played=10, wins=10, points_scored=130),
            SimpleNamespace(player_id=2, best_performance=4, matches_played=5, wins=4, points_scored=65),
            SimpleNamespace(player_id=3, best_performance=3, matches_played=3, wins=3, points_scored=39),
        ]
        self.assertEqual(melee_weights(histories, stats), {1: 25, 2: 9, 3: 11})


class PrizeTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.t = Tournament.objects.create(id=2099, name="Prize fixture", format="multi_stage",
            play_format="doublets", is_melee=True, melee_format="doublets",
            shuffle_players_after_round=True, start_date=timezone.now(),
            end_date=timezone.now()+timedelta(hours=3))
        self.stage = Stage.objects.create(tournament=self.t, stage_number=1,
            format="swiss", num_qualifiers=1, num_rounds_in_stage=1)
        self.sponsor = Sponsor.objects.create(name="Prize partner")
        configure_access(self.sponsor, pin="82197463")
        self.access = self.sponsor.partner_access
        self.offer.sponsor = self.sponsor
        self.offer.price_units = 10000
        self.offer.sponsor_credit_units = 6000
        self.offer.save()

    def reserve(self, actor=None, funding="wallet", pool=30000, sponsor=True):
        return reserve_prize(tournament=self.t, actor_id=(actor or self.b).pk,
            funding=funding, pool_units=pool, offer_id=self.offer.pk if sponsor else None,
            offer_revision=self.offer.updated_at if sponsor else None)

    def test_free_or_insufficient_funding_creates_no_plan(self):
        self.assertIsNone(settle_prize(self.t.pk))
        with self.assertRaises(InsufficientFunds):
            self.reserve()
        self.assertFalse(TournamentPrizePlan.objects.exists())
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)
        self.assertFalse(Wallet.objects.exists())

    def test_treasury_requires_manager_and_reserves_real_available_balance(self):
        award(self.b)
        contribute_player(player_id=self.b.pk, contribution_id=uuid.uuid4(), units=40000)
        with self.assertRaises(EconomyError):
            self.reserve(funding="treasury")
        plan = self.reserve(actor=self.a, funding="treasury")
        self.assertEqual(treasury_summary()["available"], 0)
        self.assertEqual(prize_escrow(plan).balance_units, 40000)
        with self.assertRaises(InsufficientFunds):
            burn_credits(actor_id=self.a.pk, burn_id=uuid.uuid4(), units=1, reason="test")
        with self.assertRaises(EconomyError):
            self.reserve(actor=self.a, funding="treasury")
        self.assertEqual(treasury_summary()["outstanding"], 100000)

    def test_prize_qr_burns_reserved_cb_and_credits_sponsor_once(self):
        award(self.b)
        plan = self.reserve()
        self.assertEqual(balance(self.b), 60000)
        self.assertEqual(prize_escrow(plan).balance_units, 40000)
        self.assertIsNone(settle_prize(self.t.pk))
        with patch("community.prize_services._official_allocations",
                   return_value=({self.a.pk: 20000, self.c.pk: 10000}, self.a.pk)):
            settle_prize(self.t.pk)
            settle_prize(self.t.pk)
        plan.refresh_from_db()
        order = MarketOrder.objects.get(prize_plan=plan)
        self.assertEqual(plan.status, "settled")
        self.assertEqual(order.buyer_id, self.a.pk)
        self.assertEqual(balance(self.a), 20000)
        self.assertEqual(balance(self.c), 10000)
        self.assertEqual(prize_escrow(plan).balance_units, 10000)
        self.assertEqual(treasury_summary()["pending"], 0)
        token = issue_collection_token(order)
        redeem_partner_collection(access_id=self.access.pk, version=self.access.version, token=token)
        with self.assertRaises(EconomyError):
            redeem_partner_collection(access_id=self.access.pk, version=self.access.version, token=token)
        self.assertEqual(balance(self.a), 20000)
        self.assertEqual(prize_escrow(plan).balance_units, 0)
        self.assertEqual(Wallet.objects.get(sponsor=self.sponsor).balance_units, 6000)
        self.assertEqual(treasury_summary()["outstanding"], 96000)
        self.assertEqual(LedgerTransaction.objects.filter(reason="sponsor_delivery").count(), 1)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 1)

    def test_refund_goes_to_funder_not_winner(self):
        award(self.b)
        plan = self.reserve(pool=0)
        with patch("community.prize_services._official_allocations", return_value=({}, self.c.pk)):
            settle_prize(self.t.pk)
        order = MarketOrder.objects.get(prize_plan=plan)
        close_order(actor_id=self.a.pk, order_id=order.pk, action="refund", reason="Unavailable")
        close_order(actor_id=self.a.pk, order_id=order.pk, action="refund", reason="Unavailable")
        self.assertEqual(balance(self.b), 100000)
        self.assertFalse(Wallet.objects.filter(player=self.c).exists())
        self.assertEqual(prize_escrow(plan).balance_units, 0)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)

    def test_cancel_only_after_archive_and_restore_budget(self):
        award(self.b)
        plan = self.reserve()
        with self.assertRaises(EconomyError):
            cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        Tournament.objects.filter(pk=self.t.pk).update(is_active=False, is_archived=True)
        with self.assertRaises(EconomyError):
            cancel_prize(tournament_id=self.t.pk, actor_id=self.c.pk)
        cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        self.assertEqual(balance(self.b), 100000)
        self.assertEqual(prize_escrow(plan).balance_units, 0)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.available_quantity, 2)

    def test_finalized_history_callback_uses_frozen_rank_and_not_live_rating(self):
        award(self.b)
        plan = self.reserve(pool=17000, sponsor=False)
        # One actual final Match with complete projection, frozen individual
        # ranks and tied top score. The budget remains fixed at 17 CB.
        team1 = Team.objects.create(name="Prize temp one", is_tournament_temp=True)
        team2 = Team.objects.create(name="Prize temp two", is_tournament_temp=True)
        rnd = Round.objects.create(tournament=self.t, stage=self.stage, number=1,
                                   number_in_stage=1, is_complete=True)
        match = Match.objects.create(tournament=self.t, stage=self.stage, round=rnd,
            team1=team1, team2=team2, status="pending")
        Match.objects.filter(pk=match.pk).update(status="completed", team1_score=13,
            team2_score=4, winner=team1, loser=team2)
        for player, team, delta, wins, points in (
                (self.a, team1, 5, 1, 13), (self.b, team1, 4, 1, 13),
                (self.c, team2, -3, 0, 4)):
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
        from tournaments.player_history import record_finalized_tournament_history
        with self.captureOnCommitCallbacks(execute=True):
            record_finalized_tournament_history(self.t, include_melee_awards=True)
        plan.refresh_from_db()
        self.assertEqual(plan.status, "settled")
        self.assertEqual(plan.result["winner_id"], self.a.pk)
        self.assertEqual(plan.result["allocations"], {str(self.a.pk): 8500, str(self.b.pk): 7556, str(self.c.pk): 944})
        self.assertEqual(prize_escrow(plan).balance_units, 0)


class PrizeCreatorTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        from courts.models import Court, CourtComplex
        from simple_creator.models import TournamentScenario
        venue = CourtComplex.objects.create(name="Prize creation complex", description="Test")
        venue.courts.add(Court.objects.create(number=89201, is_available=True))
        self.scenario = TournamentScenario.objects.create(
            name="funded-sm-test", display_name="Funded test Mêlée", description="Test",
            default_court_complex=venue, scenario_mode="super_melee", tournament_type="swiss",
            num_rounds=3, draft_type="random", is_free=True, requires_voucher=False,
            max_courts=1, recommended_courts=1)
        self.data = {"scenario": self.scenario.name, "format": "doubles", "num_courts": "1"}

    def login(self, code):
        session = self.client.session
        session["player_codename"] = code
        session.save()

    def test_free_unchanged_and_funded_creation_atomic(self):
        self.login(self.cb)
        url = reverse("create_simple_tournament")
        self.assertRedirects(self.client.post(url, self.data),
                             reverse("simple_creator_success"), fetch_redirect_response=False)
        self.assertFalse(TournamentPrizePlan.objects.exists())
        self.assertFalse(Wallet.objects.exists())
        n = Tournament.objects.count()
        data = {**self.data, "prize_funding": "wallet", "prize_pool": "30"}
        self.assertRedirects(self.client.post(url, data), reverse("simple_creator_home"),
                             fetch_redirect_response=False)
        self.assertEqual(Tournament.objects.count(), n)
        award(self.b)
        self.assertRedirects(self.client.post(url, data), reverse("simple_creator_success"),
                             fetch_redirect_response=False)
        self.assertEqual(Tournament.objects.count(), n+1)
        plan = TournamentPrizePlan.objects.get()
        self.assertEqual(plan.pool_units, 30000)
        self.assertEqual(balance(self.b), 70000)
        self.assertEqual(prize_escrow(plan).balance_units, 30000)

    def test_non_manager_cannot_charge_treasury(self):
        self.login(self.cb)
        n = Tournament.objects.count()
        self.client.post(reverse("create_simple_tournament"),
            {**self.data, "prize_funding": "treasury", "prize_pool": "1"})
        self.assertEqual(Tournament.objects.count(), n)
        self.assertFalse(TournamentPrizePlan.objects.exists())
