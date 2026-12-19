"""
Views for the Live Scoreboard system.
These views handle scoreboard updates and display without interfering with existing match logic.
"""

from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q, OuterRef, Subquery
from django.core.paginator import Paginator
from .live_score_queries import active_scoreboards
from matches.scoreboard_time import get_scoreboard_court_complex, format_score_update_time
from django.urls import reverse
import json
import logging

from .models import LiveScoreboard, ScoreUpdate, ScorekeeperRating, MatchPlayer
from friendly_games.models import PlayerCodename, FriendlyGamePlayer
from pfc_core.qr_action_auth import get_qr_action_player, issue_qr_action_token
from matches.melee_roster_resolution import (
    players_for_match_team,
    resolve_player_match_side,
)
from matches.starting_team import match_has_first_real_score
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
logger = logging.getLogger(__name__)


def _is_participant(scoreboard, codename):
    """
    Return True if *codename* belongs to an actual participant of the game
    linked to *scoreboard*.

    Friendly game:   any FriendlyGamePlayer row for that game whose player
                     has the given codename.
    Tournament match: any MatchPlayer row for that match whose player has
                     the given codename.

    Returns False if the codename is unknown, or if the player is not in
    the game roster.  Never raises.
    """
    try:
        pc = PlayerCodename.objects.select_related('player').get(codename=codename)
        player = pc.player
    except PlayerCodename.DoesNotExist:
        return False
    except Exception:
        return False

    try:
        if scoreboard.friendly_game_id:
            return FriendlyGamePlayer.objects.filter(
                game=scoreboard.friendly_game,
                player=player,
            ).exists()
        elif scoreboard.tournament_match_id:
            return MatchPlayer.objects.filter(
                match=scoreboard.tournament_match,
                player=player,
            ).exists()
    except Exception as exc:
        logger.warning(
            "_is_participant check failed for scoreboard %s codename %s: %s",
            scoreboard.id, codename, exc
        )
    return False


def _trusted_tournament_scorekeeper_codename(request, scoreboard):
    """Resolve a concrete Match participant from server-held identity only.

    The legacy Friendly scoreboard contract remains unchanged. Tournament score
    mutations never use a codename supplied in JSON: the actor is the existing
    session identity or the scoped Matches-page QR proof, and must resolve to
    the exact Match roster.
    """
    match = scoreboard.tournament_match
    if match is None:
        return None

    player = get_qr_action_player(request)
    if player is None:
        codename = request.session.get("player_codename")
        if not codename:
            return None
        try:
            player = PlayerCodename.objects.select_related("player").get(
                codename=codename.upper()
            ).player
        except PlayerCodename.DoesNotExist:
            return None

    if resolve_player_match_side(match, player) is None:
        return None
    if not MatchPlayer.objects.filter(match=match, player=player).exists():
        return None
    try:
        return PlayerCodename.objects.get(player=player).codename
    except PlayerCodename.DoesNotExist:
        return None


def _resolve_scorekeeper_names(score_history_qs):
    """
    Build a codename → player name lookup dict for a queryset of ScoreUpdate rows.
    Uses a single batch query to avoid N+1 lookups.
    Returns a dict: {codename_str: player_name_str or None}
    """
    codenames = set(
        v for v in score_history_qs.values_list('scorekeeper_codename', flat=True)
        if v
    )
    if not codenames:
        return {}
    try:
        mapping = {
            pc.codename: pc.player.name
            for pc in PlayerCodename.objects.filter(
                codename__in=codenames
            ).select_related('player')
        }
    except Exception:
        mapping = {}
    return mapping


def _score_update_payload(score_update):
    """Serialize one stored ScoreUpdate for all live-score clients."""
    if not score_update:
        return None
    display_name = ''
    try:
        display_name = PlayerCodename.objects.select_related('player').get(
            codename=score_update.scorekeeper_codename
        ).player.name
    except PlayerCodename.DoesNotExist:
        pass
    return {
        'id': score_update.id,
        'team1_score': score_update.team1_score,
        'team2_score': score_update.team2_score,
        'ts': format_score_update_time(score_update.timestamp, score_update.scoreboard),
        'by': display_name,
        'type': score_update.update_type,
    }


def _broadcast_score(scoreboard, score_update=None):
    """Push a score.updated event to all clients watching this scoreboard."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    group = f"scoreboard_{scoreboard.id}"
    payload = {
        "type": "score_updated",   # maps to score_updated() handler in consumer
        "scoreboard_id": scoreboard.id,
        "team1_score": scoreboard.team1_score,
        "team2_score": scoreboard.team2_score,
        "last_updated_by": scoreboard.last_updated_by or "",
        "is_active": scoreboard.is_active,
        # Optional metadata for clients that render score progression live.
        "score_update": _score_update_payload(score_update),
    }
    try:
        async_to_sync(channel_layer.group_send)(group, payload)
    except Exception as exc:
        logger.warning("score broadcast failed for scoreboard %s: %s", scoreboard.id, exc)
    # The Tournament Overview receives the identical read-only score event on
    # its single shared channel. It never feeds state back into this scoreboard.
    from pfc_events.tournament_overview import broadcast_score_updated
    broadcast_score_updated(scoreboard, score_update=score_update)


def live_scores_list(request):
    """List active scoreboards, with at most 20 rows per request."""
    from friendly_games.expiration import expire_stale_friendly_games
    expire_stale_friendly_games()
    qs = active_scoreboards()
    kind = request.GET.get("kind", "")
    if kind == "tournament":
        qs = qs.filter(tournament_match__isnull=False)
    elif kind == "friendly":
        qs = qs.filter(tournament_match__isnull=True)
    else:
        kind = ""

    # Resolve updater names in the page query, not one lookup per rendered row.
    names = PlayerCodename.objects.filter(
        codename=OuterRef("last_updated_by")
    ).values("player__name")[:1]
    qs = qs.select_related(
        "tournament_match__team1", "tournament_match__team2",
        "tournament_match__tournament", "friendly_game",
    ).annotate(updater_name=Subquery(names))
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    rows = list(page.object_list)
    page.object_list = rows
    context = {
        'tournament_scoreboards': [row for row in rows if row.tournament_match_id],
        'friendly_scoreboards': [row for row in rows if not row.tournament_match_id],
        'total_active': page.paginator.count,
        'page_obj': page,
        'kind': kind,
    }
    return render(request, 'matches/live_scores_list.html', context)


def scoreboard_detail(request, scoreboard_id):
    """
    Display and update a specific live scoreboard.
    This page allows authenticated users to update scores.
    """
    from pfc_core.session_utils import SessionManager
    
    scoreboard = get_object_or_404(
        LiveScoreboard.objects.select_related(
            'tournament_match',
            'tournament_match__team1',
            'tournament_match__team2',
            'tournament_match__starting_team',
        ),
        id=scoreboard_id,
    )

    # A scanned-player proof is valid only for this rendered score page. Issue
    # a separate child proof for the existing AJAX update endpoint.
    qr_score_action_token = ''
    qr_action_player = get_qr_action_player(request)
    if qr_action_player:
        qr_score_action_token = issue_qr_action_token(
            request,
            qr_action_player,
            reverse('update_scoreboard', kwargs={'scoreboard_id': scoreboard.id}),
        )
    
    # Get full score history (ordered oldest-first for progression display)
    score_history = list(scoreboard.score_updates.order_by('timestamp'))
    recent_updates = score_history  # keep backward compat alias

    # Resolve codenames → player names in one batch query (privacy: never expose raw codenames)
    scorekeeper_names = _resolve_scorekeeper_names(
        scoreboard.score_updates.all()  # pass the original queryset for the values_list
    )
    for _upd in score_history:
        _upd.scorekeeper_display_name = scorekeeper_names.get(_upd.scorekeeper_codename) or ''

    
    # Get session context for auto-filling codename
    session_context = SessionManager.get_session_context(request)
    
    # Get match and team information for submit score links
    match_id = None
    team1_id = None
    team2_id = None
    team1_name = None
    team2_name = None
    # These are presentation-only, exact side rosters for the shared player
    # score-entry UI.  Tournament/Mêlée sides resolve from MatchPlayer or the
    # Match's concrete round assignment; Friendly sides resolve from their
    # FriendlyGamePlayer rows.  Never use a general Team roster here.
    score_entry_team1_players = []
    score_entry_team2_players = []
    
    # Resolve the assigned Court Complex once for display only.
    court_complex = get_scoreboard_court_complex(scoreboard)
    if scoreboard.tournament_match:
        match_id = scoreboard.tournament_match.id
        team1_id = scoreboard.tournament_match.team1.id
        team2_id = scoreboard.tournament_match.team2.id
        team1_name = scoreboard.tournament_match.team1.name
        team2_name = scoreboard.tournament_match.team2.name
        score_entry_team1_players = players_for_match_team(
            scoreboard.tournament_match,
            scoreboard.tournament_match.team1,
        )
        score_entry_team2_players = players_for_match_team(
            scoreboard.tournament_match,
            scoreboard.tournament_match.team2,
        )
    elif scoreboard.friendly_game:
        match_id = scoreboard.friendly_game.id
        # For friendly games, we'll use the game ID as both team references
        # since friendly games don't have separate team entities
        team1_id = scoreboard.friendly_game.id  # Use game ID as placeholder
        team2_id = scoreboard.friendly_game.id  # Use game ID as placeholder
        team1_name = scoreboard.get_team1_name()
        team2_name = scoreboard.get_team2_name()
        score_entry_team1_players = [
            participant.player
            for participant in FriendlyGamePlayer.objects.filter(
                game=scoreboard.friendly_game,
                team='BLACK',
            ).select_related('player').order_by('player__name', 'player_id')
        ]
        score_entry_team2_players = [
            participant.player
            for participant in FriendlyGamePlayer.objects.filter(
                game=scoreboard.friendly_game,
                team='WHITE',
            ).select_related('player').order_by('player__name', 'player_id')
        ]
    
    # Resolve which team the current session belongs to (for single submit button).
    # A short-lived Matches-page QR proof has precedence over the phone holder's
    # normal session, so the scanned participant can complete the existing
    # score → submit-result handoff on this one browser session.
    my_team_id = None
    if scoreboard.tournament_match:
        if qr_action_player:
            try:
                qr_match_team = resolve_player_match_side(
                    scoreboard.tournament_match,
                    qr_action_player,
                )
                if qr_match_team:
                    my_team_id = qr_match_team.id
            except Exception:
                pass
        codename = request.session.get('player_codename')
        if my_team_id is None and codename:
            try:
                player_obj = PlayerCodename.objects.get(codename=codename.upper()).player
                session_match_team = resolve_player_match_side(
                    scoreboard.tournament_match,
                    player_obj,
                )
                if session_match_team:
                    my_team_id = session_match_team.id
            except Exception:
                pass
        # Fall back to team PIN session
        if my_team_id is None:
            team_pin = request.session.get('team_pin')
            if team_pin:
                try:
                    from teams.models import Team
                    t = Team.objects.get(pin=team_pin)
                    if t.id in (team1_id, team2_id):
                        my_team_id = t.id
                except Exception:
                    pass

    # The score page has a child proof for AJAX score updates. If the
    # scoreboard itself was opened through a scanned-player proof, issue a
    # second proof for the exact final-result page as well. This preserves the
    # scanned participant across Scoreboard → Submit Result without ever
    # replacing the phone holder's normal login session.
    qr_submit_action_token = ''
    if scoreboard.tournament_match and qr_action_player and my_team_id:
        qr_submit_action_token = issue_qr_action_token(
            request,
            qr_action_player,
            reverse('match_submit_result', kwargs={
                'match_id': scoreboard.tournament_match_id,
                'team_id': my_team_id,
            }),
        )
    elif scoreboard.friendly_game_id and qr_action_player:
        if FriendlyGamePlayer.objects.filter(
            game_id=scoreboard.friendly_game_id,
            player=qr_action_player,
        ).exists():
            qr_submit_action_token = issue_qr_action_token(
                request,
                qr_action_player,
                reverse('friendly_games:submit_score', kwargs={
                    'game_id': scoreboard.friendly_game_id,
                }),
            )

    # Friendly draw communication is presentation-only. The stored starting side
    # is announced until an actual score (not a 0–0 correction/reset) exists.
    friendly_starting_side_has_score = bool(
        scoreboard.friendly_game_id and any(
            update.team1_score > 0 or update.team2_score > 0
            for update in score_history
        )
    )
    friendly_starting_side_is_recipient = False
    if scoreboard.friendly_game_id and scoreboard.friendly_game.starting_team:
        try:
            starting_player = qr_action_player
            if starting_player is None:
                starting_codename = (session_context.get('session_codename') or '').upper()
                if starting_codename:
                    starting_player = PlayerCodename.objects.get(codename=starting_codename).player
            if starting_player is not None:
                friendly_starting_side_is_recipient = FriendlyGamePlayer.objects.filter(
                    game=scoreboard.friendly_game,
                    player=starting_player,
                    team=scoreboard.friendly_game.starting_team,
                ).exists()
        except (PlayerCodename.DoesNotExist, AttributeError):
            pass

    tournament_starting_team_has_score = bool(
        scoreboard.tournament_match_id
        and scoreboard.tournament_match.starting_team_id
        and match_has_first_real_score(scoreboard.tournament_match)
    )
    tournament_starting_team_is_recipient = bool(
        scoreboard.tournament_match_id
        and scoreboard.tournament_match.starting_team_id
        and my_team_id == scoreboard.tournament_match.starting_team_id
    )

    context = {
        'scoreboard': scoreboard,
        'recent_updates': recent_updates,
        'score_history': score_history,
        'score_range': range(14),  # 0-13 for rolling selectors
        'session_codename': session_context.get('session_codename'),
        'player_logged_in': session_context.get('player_logged_in', False),
        'player_name': session_context.get('player_name'),
        # Match and team context for submit score link
        'match_id': match_id,
        'team1_id': team1_id,
        'team2_id': team2_id,
        'team1_name': team1_name,
        'team2_name': team2_name,
        'score_entry_team1_players': score_entry_team1_players,
        'score_entry_team2_players': score_entry_team2_players,
        'my_team_id': my_team_id,   # session-resolved team — used for single submit button
        'has_submit_links': match_id is not None,
        # Court complex for timezone-aware timestamp display in templates
        'court_complex': court_complex,
        # Codename → player name map (privacy: templates must use this, never raw codename)
        'scorekeeper_names': scorekeeper_names,
        'qr_score_action_token': qr_score_action_token,
        'qr_submit_action_token': qr_submit_action_token,
        'starting_side_has_score': friendly_starting_side_has_score,
        'starting_side_scoreboard_id': scoreboard.id if scoreboard.friendly_game_id else None,
        'starting_side_is_recipient': friendly_starting_side_is_recipient,
        'starting_team_has_score': tournament_starting_team_has_score,
        'starting_team_scoreboard_id': scoreboard.id if scoreboard.tournament_match_id else None,
        'starting_team_is_recipient': tournament_starting_team_is_recipient,
    }
    
    return render(request, 'matches/scoreboard_detail.html', context)


@require_http_methods(["POST"])
def update_scoreboard(request, scoreboard_id):
    """
    Update scoreboard scores via AJAX.
    Requires codename authentication.
    """
    try:
        scoreboard = get_object_or_404(
            LiveScoreboard.objects.select_related('tournament_match'),
            id=scoreboard_id,
        )
        
        # Parse JSON data
        data = json.loads(request.body)
        team1_score = int(data.get('team1_score', 0))
        team2_score = int(data.get('team2_score', 0))
        scorekeeper_codename = data.get('codename', '').strip().upper()
        tracking_delegated = bool(data.get('tracking_delegated', False))
        if tracking_delegated:
            from match_tracking.services import delegated_scorekeeper_codename_for_scoreboard
            scorekeeper_codename = delegated_scorekeeper_codename_for_scoreboard(request, scoreboard)
            if not scorekeeper_codename:
                return JsonResponse(
                    {'success': False, 'error': 'This browser no longer has an active Match Tracking delegation for this match.'},
                    status=403,
                )
        elif scoreboard.tournament_match_id:
            scorekeeper_codename = _trusted_tournament_scorekeeper_codename(request, scoreboard)
            if not scorekeeper_codename:
                return JsonResponse(
                    {'success': False, 'error': 'Tournament score updates require a valid Match session or QR authorization.'},
                    status=403,
                )
        else:
            qr_action_player = get_qr_action_player(request)
            if qr_action_player:
                try:
                    scorekeeper_codename = PlayerCodename.objects.get(player=qr_action_player).codename
                except PlayerCodename.DoesNotExist:
                    return JsonResponse({'success': False, 'error': 'Scanned player authorization is no longer valid.'}, status=403)
        
        # Validate inputs
        if not scorekeeper_codename:
            return JsonResponse({
                'success': False,
                'error': 'Codename is required'
            })
        
        if not (0 <= team1_score <= 13 and 0 <= team2_score <= 13):
            return JsonResponse({
                'success': False,
                'error': 'Scores must be between 0 and 13'
            })
        
        # Optional: Validate codename exists (for better UX, but not required)
        codename_exists = PlayerCodename.objects.filter(codename=scorekeeper_codename).exists()

        # ── Participant-only permission check ──────────────────────────────────
        # Only players who are actually in this game/match may update the score.
        # Visitors, unrelated players, and public viewers are rejected here.
        if not _is_participant(scoreboard, scorekeeper_codename):
            logger.warning(
                "Scoreboard %s: update rejected — codename %s is not a participant",
                scoreboard_id, scorekeeper_codename,
            )
            return JsonResponse(
                {
                    'success': False,
                    'error': 'Only participants of this game may update the score.',
                },
                status=403,
            )
        # ──────────────────────────────────────────────────────────────────────

        # Determine update_type for pétanque scoring.
        # In pétanque, a single end can award multiple points (1–6) to ONE team.
        # increment: exactly one team's score increased (by any amount), the other stayed the same.
        # correction: both teams' scores changed, any score decreased, or any other anomaly.
        prev_t1 = scoreboard.team1_score
        prev_t2 = scoreboard.team2_score
        delta1 = team1_score - prev_t1
        delta2 = team2_score - prev_t2
        is_normal_increment = (
            (delta1 > 0 and delta2 == 0) or   # team1 scored, team2 unchanged
            (delta1 == 0 and delta2 > 0)       # team2 scored, team1 unchanged
        )
        update_type = 'increment' if is_normal_increment else 'correction'

        # Update the scoreboard
        scoreboard.update_scores(team1_score, team2_score, scorekeeper_codename)
        
        # Create score update record
        score_update = ScoreUpdate.objects.create(
            scoreboard=scoreboard,
            team1_score=team1_score,
            team2_score=team2_score,
            scorekeeper_codename=scorekeeper_codename,
            update_type=update_type
        )
        # Existing Match Tracking authorization is the proof; the logged-in
        # operator is distinct from the participant whose QR authorized scoring.
        if tracking_delegated and is_normal_increment:
            from community.helper_rewards import capture_score_helper
            capture_score_helper(request, scoreboard, score_update)
        score_update_data = _score_update_payload(score_update)
        
        # Prepare response
        response_data = {
            'success': True,
            'team1_score': scoreboard.team1_score,
            'team2_score': scoreboard.team2_score,
            'last_updated_by': scoreboard.last_updated_by,
            'is_active': scoreboard.is_active,
            'codename_exists': codename_exists,
            'score_update': score_update_data,
        }
        
        # Inform players when a score reaches 13 (game likely complete)
        if team1_score >= 13 or team2_score >= 13:
            response_data['message'] = 'Score reached 13 — ready to submit final result.'

        # Broadcast updated score to all spectators and players watching this scoreboard
        _broadcast_score(scoreboard, score_update=score_update)
        
        return JsonResponse(response_data)
        
    except ValueError as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        })
    except Exception as e:
        logger.error(f"Error updating scoreboard {scoreboard_id}: {e}")
        return JsonResponse({
            'success': False,
            'error': 'An error occurred while updating scores'
        })


@require_http_methods(["POST"])
def reset_scoreboard(request, scoreboard_id):
    """
    Reset scoreboard to 0-0.
    Requires codename authentication.
    """
    try:
        scoreboard = get_object_or_404(
            LiveScoreboard.objects.select_related('tournament_match'),
            id=scoreboard_id,
        )
        
        # Parse JSON data
        data = json.loads(request.body)
        scorekeeper_codename = data.get('codename', '').strip().upper()
        if scoreboard.tournament_match_id:
            scorekeeper_codename = _trusted_tournament_scorekeeper_codename(request, scoreboard)
            if not scorekeeper_codename:
                return JsonResponse(
                    {'success': False, 'error': 'Tournament score resets require a valid Match session or QR authorization.'},
                    status=403,
                )
        else:
            qr_action_player = get_qr_action_player(request)
            if qr_action_player:
                try:
                    scorekeeper_codename = PlayerCodename.objects.get(player=qr_action_player).codename
                except PlayerCodename.DoesNotExist:
                    return JsonResponse({'success': False, 'error': 'Scanned player authorization is no longer valid.'}, status=403)
        
        if not scorekeeper_codename:
            return JsonResponse({
                'success': False,
                'error': 'Codename is required'
            })

        # ── Participant-only permission check ──────────────────────────────────
        # Only players who are actually in this game/match may reset the score.
        if not _is_participant(scoreboard, scorekeeper_codename):
            logger.warning(
                "Scoreboard %s: reset rejected — codename %s is not a participant",
                scoreboard_id, scorekeeper_codename,
            )
            return JsonResponse(
                {
                    'success': False,
                    'error': 'Only participants of this game may reset the score.',
                },
                status=403,
            )
        # ──────────────────────────────────────────────────────────────────────

        # Reset the scoreboard
        scoreboard.reset_scores(scorekeeper_codename)
        
        # Create score update record
        score_update = ScoreUpdate.objects.create(
            scoreboard=scoreboard,
            team1_score=0,
            team2_score=0,
            scorekeeper_codename=scorekeeper_codename,
            update_type='reset'
        )
        
        # Broadcast reset to all spectators and players watching this scoreboard
        _broadcast_score(scoreboard, score_update=score_update)

        return JsonResponse({
            'success': True,
            'team1_score': 0,
            'team2_score': 0,
            'last_updated_by': scorekeeper_codename,
            'is_active': True,
            'message': 'Scoreboard reset to 0-0'
        })
        
    except Exception as e:
        logger.error(f"Error resetting scoreboard {scoreboard_id}: {e}")
        return JsonResponse({
            'success': False,
            'error': 'An error occurred while resetting scores'
        })


def scoreboard_embed(request, scoreboard_id):
    """
    Embeddable scoreboard view for displaying on external screens.
    This remains read-only; the compact current-end tracking feed is a public
    projection of already-recorded, explicitly permitted actions only.
    """
    scoreboard = get_object_or_404(LiveScoreboard, id=scoreboard_id)
    from match_tracking.services import current_end_actions_for_scoreboard

    context = {
        'scoreboard': scoreboard,
        'current_end_actions': current_end_actions_for_scoreboard(scoreboard),
    }

    return render(request, 'matches/scoreboard_embed.html', context)


def score_history(request, scoreboard_id):
    """
    Full score progression history for a scoreboard.
    Accessible from both the scoreboard detail page and the match/game detail pages.
    """
    scoreboard = get_object_or_404(LiveScoreboard, id=scoreboard_id)

    # Full history ordered oldest-first for chronological progression
    history = list(scoreboard.score_updates.order_by('timestamp'))

    # Resolve codenames → player names in one batch query (privacy: never expose raw codenames)
    scorekeeper_names = _resolve_scorekeeper_names(
        scoreboard.score_updates.all()  # pass the original queryset for the values_list
    )
    for _upd in history:
        _upd.scorekeeper_display_name = scorekeeper_names.get(_upd.scorekeeper_codename) or ''

    # Determine final score from the last history entry (or current scoreboard state)
    final_score_t1 = None
    final_score_t2 = None
    if history:
        last = history[-1]  # history is now a list, use index instead of .last()
        if last:
            final_score_t1 = last.team1_score
            final_score_t2 = last.team2_score
    elif not scoreboard.is_active:
        final_score_t1 = scoreboard.team1_score
        final_score_t2 = scoreboard.team2_score

    # Smart back URL: prefer the match/game detail page
    back_url = None
    if scoreboard.tournament_match:
        back_url = reverse('match_detail', kwargs={'match_id': scoreboard.tournament_match.id})
    elif scoreboard.friendly_game:
        back_url = reverse('friendly_games:game_detail', kwargs={'game_id': scoreboard.friendly_game.id})
    if not back_url:
        back_url = reverse('scoreboard_detail', kwargs={'scoreboard_id': scoreboard_id})

    # Resolve the assigned Court Complex for display only; stored timestamps remain unchanged.
    court_complex = get_scoreboard_court_complex(scoreboard)

    context = {
        'scoreboard': scoreboard,
        'score_history': history,
        'final_score_t1': final_score_t1,
        'final_score_t2': final_score_t2,
        'back_url': back_url,
        # Court complex for timezone-aware timestamp display in templates
        'court_complex': court_complex,
        # Codename → player name map (privacy: templates must use this, never raw codename)
        'scorekeeper_names': scorekeeper_names,
    }
    return render(request, 'matches/score_history.html', context)


@require_http_methods(["POST"])
def rate_scorekeeper(request, scoreboard_id):
    """
    Allow players to rate scorekeeper accuracy after match completion.
    This is optional functionality for future scorekeeper reputation system.
    """
    try:
        scoreboard = get_object_or_404(LiveScoreboard, id=scoreboard_id)
        
        # Parse form data
        rater_codename = request.POST.get('rater_codename', '').strip().upper()
        accuracy_rating = int(request.POST.get('accuracy_rating', 0))
        feedback = request.POST.get('feedback', '').strip()
        
        # Validate inputs
        if not rater_codename:
            messages.error(request, 'Codename is required')
            return redirect('scoreboard_detail', scoreboard_id=scoreboard_id)
        
        if not (1 <= accuracy_rating <= 5):
            messages.error(request, 'Rating must be between 1 and 5')
            return redirect('scoreboard_detail', scoreboard_id=scoreboard_id)
        
        # Create or update rating
        rating, created = ScorekeeperRating.objects.get_or_create(
            scoreboard=scoreboard,
            rater_codename=rater_codename,
            defaults={
                'accuracy_rating': accuracy_rating,
                'feedback': feedback,
            }
        )
        
        if not created:
            # Update existing rating
            rating.accuracy_rating = accuracy_rating
            rating.feedback = feedback
            rating.save()
            messages.success(request, 'Your rating has been updated')
        else:
            messages.success(request, 'Thank you for rating the scorekeeper!')
        
        return redirect('scoreboard_detail', scoreboard_id=scoreboard_id)
        
    except Exception as e:
        logger.error(f"Error rating scorekeeper for scoreboard {scoreboard_id}: {e}")
        messages.error(request, 'An error occurred while submitting your rating')
        return redirect('scoreboard_detail', scoreboard_id=scoreboard_id)
