"""Reuse trusted PFC authorization; never treat delegated identity as operator.

Evidence is captured only from successful server-side actions, not new client
endpoints. Existing sports operations must survive reward failures.
"""
import logging

from django.db import transaction
from django.utils import timezone

from .integration import pilot_config, _eligible, _player_id, _grant, schedule_reward, completed_pack
from .models import HelperEvent

logger = logging.getLogger(__name__)


def _actor(request, config):
    player_id = _player_id(request.session.get("player_codename"))
    return player_id if _eligible(config, player_id, timezone.now()) else None


def _capture(kind, actor_id, source_id, evidence_id):
    return HelperEvent.objects.get_or_create(
        kind=kind, player_id=actor_id, source_id=str(source_id),
        evidence_id=str(evidence_id))[0]


def capture_score_helper(request, scoreboard, update):
    config = pilot_config()
    if not config:
        return
    try:
        from matches.views_scoreboard import _is_participant
        from match_tracking.services import delegated_scorekeeper_codename_for_scoreboard
        from matches.melee_roster_resolution import resolve_player_match_side
        from teams.models import Player
        with transaction.atomic():
            actor = _actor(request, config)
            code = request.session.get("player_codename", "").upper()
            if not actor or not code or _is_participant(scoreboard, code):
                return
            if scoreboard.tournament_match_id and resolve_player_match_side(
                    scoreboard.tournament_match, Player.objects.get(pk=actor)) is not None:
                return
            authorized = delegated_scorekeeper_codename_for_scoreboard(request, scoreboard)
            if not authorized or authorized != update.scorekeeper_codename:
                return
            if update.update_type != "increment" or update.scoreboard_id != scoreboard.pk:
                return
            event = _capture("score", actor, scoreboard.pk, update.pk)
            if not scoreboard.friendly_game_id:
                schedule_reward("score_helper", event.pk)
    except Exception:
        logger.exception("Score helper capture failed: scoreboard=%s", scoreboard.pk)


@transaction.atomic
def reward_score_helper(event_id):
    from matches.models import ScoreUpdate
    config = pilot_config()
    if not config:
        return
    event = HelperEvent.objects.filter(pk=event_id, kind="score").first()
    if not event:
        return
    update = ScoreUpdate.objects.select_related("scoreboard").filter(
            pk=event.evidence_id, scoreboard_id=event.source_id, update_type="increment").first()
    if not update:
        return
    if update.scoreboard.friendly_game_id:
        from .friendly_eligibility import eligible_friendly_result
        if not eligible_friendly_result(update.scoreboard.friendly_game_id):
            return
    # One reward per helper and match/scoreboard, never per end or click.
    _grant(config, event.player_id, "third_party_score", "scoreboard",
           event.source_id, event.created_at)


def reward_friendly_score_helpers(result, config):
    """Called only by the validated Friendly processor after eligibility succeeds."""
    from django.db.models import Exists, OuterRef, CharField, Min
    from django.db.models.functions import Cast
    from matches.models import LiveScoreboard, ScoreUpdate
    board_id = LiveScoreboard.objects.filter(friendly_game_id=result.game_id).values_list("pk", flat=True).first()
    if board_id is None:
        return
    valid = ScoreUpdate.objects.filter(scoreboard_id=board_id, update_type="increment").annotate(
        evidence=Cast("pk", output_field=CharField())).filter(evidence=OuterRef("evidence_id"))
    actors = HelperEvent.objects.filter(kind="score", source_id=str(board_id),
        created_at__gte=config[1]).annotate(valid=Exists(valid)).filter(valid=True).values(
        "player_id").annotate(first_at=Min("created_at")).order_by("player_id")
    for actor in actors:
        _grant(config, actor["player_id"], "third_party_score", "scoreboard", board_id, actor["first_at"])


def capture_practice_helper(request, session, shot):
    config = pilot_config()
    if not config:
        return
    try:
        from practice.views import _practice_grants, _selected_practice_key
        with transaction.atomic():
            actor = _actor(request, config)
            owner = _player_id(session.player_codename)
            grants = _practice_grants(request)
            grant = grants.get(_selected_practice_key(request, grants))
            if not actor or not owner or actor == owner or not grant:
                return
            if (grant.get("session_id") != str(session.pk) or
                    grant.get("codename") != session.player_codename or
                    grant.get("practice_type") != session.practice_type or shot.session_id != session.pk):
                return
            _capture("training", actor, session.pk, shot.pk)
    except Exception:
        logger.exception("Practice helper capture failed: session=%s", session.pk)


@transaction.atomic
def reward_training_helpers(session_id):
    from practice.models import PracticeSession
    config = pilot_config()
    if not config:
        return
    session = PracticeSession.objects.filter(pk=session_id).first()
    if not session or not completed_pack(session):
        return
    valid_shots = {str(pk) for pk in session.shots.values_list("pk", flat=True)}
    events = HelperEvent.objects.filter(kind="training", source_id=str(session_id))
    for actor in sorted({e.player_id for e in events if e.evidence_id in valid_shots
                         and e.created_at >= config[1]}):
        _grant(config, actor, "delegated_training", "practice_session",
               session.pk, session.ended_at)


def capture_super_melee_creator(request, tournament):
    config = pilot_config()
    if not config or not tournament.is_melee or not tournament.shuffle_players_after_round:
        return
    try:
        with transaction.atomic():
            actor = _actor(request, config)
            if actor:
                _capture("super_melee", actor, tournament.pk, tournament.pk)
    except Exception:
        logger.exception("Super Melee creator capture failed: tournament=%s", tournament.pk)


@transaction.atomic
def reward_super_melee(tournament_id):
    from tournaments.models import Tournament
    from tournaments.player_history import _is_finalized_for_history
    config = pilot_config()
    if not config:
        return
    tournament = Tournament.objects.filter(pk=tournament_id, is_melee=True,
                                          shuffle_players_after_round=True).first()
    if not tournament or not _is_finalized_for_history(tournament):
        return
    from community.checkin_services import physical_venue
    from simple_creator.venue_policy import is_physical_venue
    venue = physical_venue(tournament)
    if venue is None or not is_physical_venue(venue) or not venue.allows_venue_rewards():
        return
    event = HelperEvent.objects.filter(kind="super_melee", source_id=str(tournament_id)).order_by(
        "created_at", "pk").first()
    if event:
        _grant(config, event.player_id, "super_melee", "tournament",
               tournament.pk, event.created_at)
