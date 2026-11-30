"""Multi-match tracking: resolve a player QR to exactly one active game.

The match-scoped tracking session, practice sessions and shots remain shared with
ordinary Match Tracking. Multi-match QR grants do not authorize score changes.
"""
import json

from django.http import JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from .models import MatchTrackingSession, TrackingAuthorization
from .services import authorize_player, multi_delegations, remember_multi_delegation
from .views import _get_player_shot_stats, _is_tracking_active


def _active_matches(player_id):
    from matches.models import MatchPlayer
    from friendly_games.models import FriendlyGamePlayer

    matches = MatchPlayer.objects.filter(
        player_id=player_id, match__status__in=("active", "ACTIVE")
    ).values_list("match_id", flat=True).distinct()
    games = FriendlyGamePlayer.objects.filter(
        player_id=player_id, game__status__in=("ACTIVE", "active")
    ).values_list("game_id", flat=True).distinct()
    return [("match", pk) for pk in matches] + [("game", pk) for pk in games]


def _payload(authorization):
    session = authorization.tracking_session
    return {
        "player_id": authorization.player_id,
        "player_name": authorization.player.name,
        "match_type": session.match_type,
        "match_pk": session.match_pk,
        "tracking_session_id": session.pk,
        "stats": _get_player_shot_stats(
            authorization.player_id, session.match_type, session.match_pk
        ),
    }


@require_http_methods(["GET"])
def multi_tracking_page(request):
    return render(request, "match_tracking/multi_tracking_page.html", {
        "qr_resolve_url": "/matches/api/qr-resolve/",
        "players": [],
    })


@require_http_methods(["POST"])
def multi_authorize(request):
    from friendly_games.models import PlayerCodename

    proof = request.session.pop("qr_resolved_codename", None)
    request.session.modified = True
    if not proof:
        return JsonResponse({"ok": False, "error": _("Scan the player QR card again.")}, status=403)
    try:
        player_id = int(json.loads(request.body)["player_id"])
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False, "error": _("Invalid request")}, status=400)
    pc = PlayerCodename.objects.select_related("player").filter(codename=proof).first()
    if not pc or pc.player_id != player_id:
        return JsonResponse({"ok": False, "error": _("QR identity mismatch")}, status=403)

    candidates = _active_matches(player_id)
    if not candidates:
        return JsonResponse({"ok": False, "error": _("This player has no active match.")}, status=409)
    if len(candidates) != 1:
        return JsonResponse({"ok": False, "error": _("This player has more than one active match.")}, status=409)
    match_type, match_pk = candidates[0]
    if not _is_tracking_active(match_type, match_pk):
        return JsonResponse({"ok": False, "error": _("Match is no longer active")}, status=409)
    session, authorization = authorize_player(match_type, match_pk, pc.player, pc.codename)
    remember_multi_delegation(request, session, authorization)
    return JsonResponse({"ok": True, "player": _payload(authorization)})


@require_http_methods(["GET"])
def multi_players(request):
    grants = multi_delegations(request)
    authorized = TrackingAuthorization.objects.select_related("player", "tracking_session").filter(
        pk__in=list(grants.values()), is_active=True,
        tracking_session__status=MatchTrackingSession.STATUS_ACTIVE,
    )
    by_id = {auth.pk: auth for auth in authorized}
    players = []
    active_by_scope = {}
    for key, auth_id in grants.items():
        auth = by_id.get(auth_id)
        if not auth:
            continue
        session = auth.tracking_session
        scope = (session.match_type, session.match_pk)
        if key != f"{scope[0]}:{scope[1]}:{auth.player_id}":
            continue
        if scope not in active_by_scope:
            active_by_scope[scope] = _is_tracking_active(*scope)
        if active_by_scope[scope]:
            players.append(_payload(auth))
    return JsonResponse({"ok": True, "players": players})
