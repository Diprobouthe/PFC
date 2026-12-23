"""Trusted PFC completion adapters; no new client endpoints.

Reward failures are isolated from the sporting workflow. Explicit recovery
can replay persisted sources by ID. A pilot is opt-in by server configuration,
not by mutable sports-team membership or client input.
"""
import logging
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import LedgerEntry, LedgerTransaction, Wallet
from .services import UNITS_PER_CREDIT, award_reward

logger = logging.getLogger(__name__)


def pilot_config(*, player_id=None):
    if not getattr(settings, "COMMUNITY_ECONOMY_ENABLED", False):
        return None
    try:
        if getattr(settings, "COMMUNITY_HISTORICAL_LAUNCH", False):
            from .models import RewardPolicy
            from .historical_launch import eligible_players
            from teams.models import Player
            policy = RewardPolicy.objects.filter(pk=2, initial_units=0).first()
            if not policy:
                return None
            roster_qs = eligible_players(Player)
            if player_id is not None:
                roster_qs = roster_qs.filter(pk=player_id)
            roster = frozenset(roster_qs.values_list("pk", flat=True))
            return roster, policy.effective_at, ZoneInfo(settings.COMMUNITY_PILOT_TIMEZONE)
        roster = frozenset(int(x.strip()) for x in
                           settings.COMMUNITY_PILOT_PLAYER_IDS.split(",") if x.strip())
        start = parse_datetime(settings.COMMUNITY_PILOT_START)
        zone = ZoneInfo(settings.COMMUNITY_PILOT_TIMEZONE)
        if not roster or min(roster) <= 0 or start is None or timezone.is_naive(start):
            return None
        return roster, start, zone
    except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
        logger.error("Invalid community pilot configuration; rewards disabled")
        return None


def _player_id(codename):
    from friendly_games.models import PlayerCodename
    return PlayerCodename.objects.filter(codename=codename.upper()).values_list(
        "player_id", flat=True).first() if codename else None


def _eligible(config, player_id, at):
    return bool(config and player_id in config[0] and at and
                config[1] <= at <= timezone.now())


def _grant(config, player_id, reward, source_type, source_id, at, daily=False):
    if not _eligible(config, player_id, at):
        return
    award_reward(player_id=player_id, reward="initial", source_type="player",
                 source_id=player_id, at=at)
    award_reward(player_id=player_id, reward=reward, source_type=source_type,
                 source_id=source_id, at=at,
                 daily_key=at.astimezone(config[2]).date().isoformat() if daily else None)


@transaction.atomic
def process_presence(entry_id):
    from billboard.models import BillboardEntry
    config = pilot_config()
    if not config:
        return
    entry = BillboardEntry.objects.select_related('court_complex').filter(pk=entry_id).first()
    if not entry:
        return
    gps_verified = entry.presence_source == BillboardEntry.PRESENCE_SOURCE_MANUAL and entry.location_verification in {
        BillboardEntry.LOCATION_VERIFICATION_NORMAL_RADIUS,
        BillboardEntry.LOCATION_VERIFICATION_ACCURACY_ASSISTED,
        BillboardEntry.LOCATION_VERIFICATION_USER_CONFIRMED_AMBIGUOUS,
    }
    if entry.action_type == 'AT_BUSINESS':
        # The trusted check-in was authorized when recorded. A later venue
        # deactivation must not change the eligibility of historical evidence.
        if entry.business_id and (gps_verified or (
                entry.business_checkin_id and entry.business_checkin_access_version is not None
                and entry.presence_source == BillboardEntry.PRESENCE_SOURCE_PARTNER
                and entry.location_verification == BillboardEntry.LOCATION_VERIFICATION_PARTNER)):
            _grant(config, _player_id(entry.codename), 'presence', 'billboard_entry',
                   entry.pk, entry.created_at, daily=True)
        return
    if entry.action_type != "AT_COURTS" or not gps_verified:
        return
    if not entry.court_complex or not entry.court_complex.allows_venue_rewards():
        return
    # Actual server-created timestamp, never client scheduled_date.
    _grant(config, _player_id(entry.codename), "presence", "billboard_entry",
           entry.pk, entry.created_at, daily=True)


@transaction.atomic
def process_friendly(game_id):
    from .friendly_eligibility import eligible_friendly_result
    config = pilot_config()
    if not config:
        return
    result = eligible_friendly_result(game_id)
    if not result:
        return
    game = result.game
    at = game.completed_at
    if not at or at < config[1] or result.submitted_by_team == result.validated_by_team:
        return
    roster = {p.player_id: p.team for p in game.players.filter(codename_verified=True)}
    submitter = _player_id(result.submitter_codename)
    validator = _player_id(result.validator_codename)
    if (not submitter or not validator or submitter == validator or
            roster.get(submitter) != result.submitted_by_team or
            roster.get(validator) != result.validated_by_team):
        return
    # Reward every verified participant, not only the two score actors.
    for player_id in sorted(roster):
        _grant(config, player_id, "friendly_participation", "friendly_game", game.pk, at)
    # A verified host may also organize a game without playing in it.
    _grant(config, game.creator_player_id, "friendly_initiation", "friendly_game", game.pk, at)
    _grant(config, submitter, "result_submission", "friendly_game", game.pk, at)
    _grant(config, validator, "result_validation", "friendly_game", game.pk, at)
    # Friendly scorekeepers earn only after the same eligible final result.
    from .helper_rewards import reward_friendly_score_helpers
    reward_friendly_score_helpers(result, config)


def completed_pack(session):
    from practice import guided_limits, pointing_scenarios
    if session.is_active or not session.ended_at or session.distance == "ing":
        return False
    if session.practice_type == "pointing" and session.drill_type == pointing_scenarios.PACK_ID:
        expected = pointing_scenarios.TOTAL_ATTEMPTS
        per_atelier = pointing_scenarios.ATTEMPTS_PER_SCENARIO
    elif session.practice_type == "shooting" and session.drill_type in guided_limits.GUIDED_DRILLS:
        expected = guided_limits.total_attempts(session.drill_type)
        per_atelier = guided_limits.attempts_per_atelier(session.drill_type)
    else:
        return False
    shots = list(session.shots.values_list("atelier", flat=True))
    return len(shots) == expected and all(
        shots.count(i) == per_atelier for i in range(1, 6))


@transaction.atomic
def process_training(session_id):
    from practice.models import PracticeSession
    config = pilot_config()
    if not config:
        return
    session = PracticeSession.objects.filter(pk=session_id).first()
    if not session or not completed_pack(session):
        return
    from .service_pricing import has_practice_deposit
    if has_practice_deposit(session.pk):
        return
    # Delegated QR entry belongs to the practice owner, not the phone operator.
    _grant(config, _player_id(session.player_codename), "training", "practice_session",
           session.pk, session.ended_at, daily=True)


def process_crowd(event_id):
    from .crowd_rewards import process_crowd_report
    return process_crowd_report(event_id)


def process_training_helpers(session_id):
    from .helper_rewards import reward_training_helpers
    return reward_training_helpers(session_id)


def process_super_melee(tournament_id):
    from .helper_rewards import reward_super_melee
    return reward_super_melee(tournament_id)


def process_tournament_prize(tournament_id):
    from .prize_services import settle_prize
    return settle_prize(tournament_id)


def process_tournament_entry(tournament_id):
    from .entry_services import settle_entries
    return settle_entries(tournament_id)


def process_score_helper(event_id):
    from .helper_rewards import reward_score_helper
    return reward_score_helper(event_id)


PROCESSORS = {"presence": process_presence, "friendly": process_friendly,
              "training": process_training, "crowd": process_crowd,
              "training_helpers": process_training_helpers,
              "super_melee": process_super_melee, "score_helper": process_score_helper,
              "tournament_prize": process_tournament_prize,
              "tournament_entry": process_tournament_entry}


def schedule_reward(kind, source_id):
    """Run only after the authoritative operation commits; do not break PFC."""
    if not pilot_config():
        return

    def callback():
        try:
            PROCESSORS[kind](source_id)
        except Exception:
            logger.exception("Community reward failed: kind=%s source=%s", kind, source_id)
    transaction.on_commit(callback)


def private_wallet_summary(player_id):
    config = pilot_config()
    if not config or player_id not in config[0] or timezone.now() < config[1]:
        return None
    try:
        wallet = Wallet.objects.filter(player_id=player_id).first()
        if not wallet:
            if getattr(settings, "COMMUNITY_HISTORICAL_LAUNCH", False):
                return {"balance": 0, "earned": 0, "reinvested": 0}
            return {"pending": True}
        entries = LedgerEntry.objects.filter(wallet=wallet)
        earned = entries.filter(delta_units__gt=0).filter(
            Q(transaction__kind="mint") & ~Q(transaction__reason="initial") |
            Q(transaction__kind="settle")
        ).aggregate(total=Sum("delta_units"))["total"] or 0
        reversed_earned = entries.filter(
            transaction__kind="reversal", transaction__reverses__kind="mint",
        ).exclude(transaction__reverses__reason="initial").aggregate(
            total=Sum("delta_units"))["total"] or 0
        settled_tasks = LedgerTransaction.objects.filter(
            kind="settle", source_type="task").values("source_id")
        reinvested = entries.filter(
            transaction__kind="reserve", transaction__source_type="task",
            transaction__source_id__in=settled_tasks,
            delta_units__lt=0,
        ).aggregate(total=Sum("delta_units"))["total"] or 0
        def credits(n):
            return Decimal(n) / UNITS_PER_CREDIT
        return {"balance": credits(wallet.balance_units),
                "earned": credits(earned + reversed_earned),
                "reinvested": credits(-reinvested)}
    except Exception:
        logger.exception("Community wallet read failed: player=%s", player_id)
        return None
