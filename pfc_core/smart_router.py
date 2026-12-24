"""
Smart Router — Decision-State Routing Engine
=============================================

Replaces the old "relevant page" routing with "decision-state page" routing.

Design Principle:
    Skip all intermediary pages that only confirm information the system
    already knows. Route directly to the furthest deterministic page that
    can be reached safely.

Priority Order (CRITICAL — score actions always beat friendly games):
    1.  Score validation (tournament)              → validate_result page
    2a. Tournament active, pregame running          → match_detail (countdown)
    2b. Tournament active, scoreboard exists        → scoreboard_detail (live score)
    2c. Tournament active, no scoreboard            → match_detail (submit from there)
    2d. Score submission (opponent submitted first) → submit_result page
    3.  Friendly game needing YOUR validation       → validate_result page
    4.  Tournament: pending_verification            → activate page (pick players)
    5.  Tournament: pending                         → activate page (pick players)
    6.  Active/live friendly game (player in it)    → game_detail / scoreboard
    7.  Location-aware joinable friendly game       → join page (prefilled/preview)
    8.  Waiting for opponent validation (friendly)  → game_detail page
    9.  Waiting for players / pre-start (friendly)  → game_detail page
    10. Waiting for opponent (tournament, info only) → match_detail page

Freshness:
    Friendly games carry a freshness_score (0-100). Only games with
    freshness_score > 0 (i.e. < 24h old) are considered by the
    location-aware shortcut. Stale games are excluded.

For cases 1-5 the router jumps PAST the intermediary list/detail pages
directly to the decision URL. For cases 6-8 there is no decision to make,
so the info page is the correct destination.
"""

from django.shortcuts import redirect, render
from django.urls import reverse
from django.db.models import Count, Exists, OuterRef, Q
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from urllib.parse import urlencode

from matches.models import Match, MatchActivation, MatchResult, LiveScoreboard
from django.utils import timezone as _tz
from django.utils.translation import gettext as _
from friendly_games.models import (
    PlayerCodename, FriendlyGame, FriendlyGamePlayer, FriendlyGameResult
)
from friendly_games.join_codes import join_game_url
from friendly_games.court_utils import SESSION_PREF_COMPLEX_KEY
from billboard.presence_query import current_player_court_presence
from teams.models import Player


# ---------------------------------------------------------------------------
# Priority constants (lower number = higher priority)
# SCORE ACTIONS are always highest priority.
# ---------------------------------------------------------------------------
PRIORITY_TOURNAMENT_WAITING_VALIDATE   = 10   # Score validation (tournament)
PRIORITY_TOURNAMENT_ACTIVE_SUBMIT      = 20   # Score submission (active match)
PRIORITY_FRIENDLY_NEEDS_VALIDATION     = 30   # Friendly game score validation
PRIORITY_ACTIVE_PRACTICE                = 90   # Fallback only when no current match/friendly action
PRIORITY_TOURNAMENT_NEEDS_ACTIVATION   = 40   # Opponent activated, you haven't
PRIORITY_TOURNAMENT_PENDING            = 50   # Nobody activated yet
PRIORITY_FRIENDLY_ACTIVE               = 55   # Active/live friendly game (player in it)
PRIORITY_FRIENDLY_NEARBY_JOIN          = 62   # Location-aware joinable game
PRIORITY_FRIENDLY_WAITING              = 70   # Waiting for opponent validation
PRIORITY_FRIENDLY_SETUP                = 75   # Waiting for players / pre-start
PRIORITY_TOURNAMENT_WAITING_OPPONENT   = 80   # Waiting for opponent (info only)


def _session_player(request):
    """Resolve the session player; scanned QR identity stays independent.

    Cache the player ID paired to its codename. Existing sessions are upgraded
    lazily and stale/mismatched pairs fall back to codename resolution.
    """
    codename = request.session.get('player_codename')
    if not codename:
        return None
    player_id = request.session.get('smart_router_player_id')
    if player_id and request.session.get('smart_router_player_codename') == codename:
        player = Player.objects.filter(pk=player_id).first()
        if player is not None:
            return player
    try:
        pc = PlayerCodename.objects.select_related('player').get(codename=codename)
    except PlayerCodename.DoesNotExist:
        request.session.pop('smart_router_player_id', None)
        request.session.pop('smart_router_player_codename', None)
        return None
    request.session['smart_router_player_id'] = pc.player_id
    request.session['smart_router_player_codename'] = codename
    return pc.player


def _resolve_active_practice(request):
    """Return to an existing practice, including one authorised by player QR.

    A QR grant belongs to this browser session, not the logged-in player's
    identity. Reuse the practice module's authorization resolver so Smart
    cannot choose a different owner from the shot-recording endpoints.

    A grant without session_id authorises starting a practice, but does not
    represent a practice already in progress.
    """
    from practice.views import (
        _practice_active_session, _practice_grants, _selected_practice_key,
    )
    grants = _practice_grants(request)
    selected = _selected_practice_key(request, grants)
    if selected == 'self' and not (request.session.get('session_active')
                                   and request.session.get('player_codename')):
        return None
    if selected != 'self' and not grants[selected].get('session_id'):
        return None

    active = _practice_active_session(request)
    if active is None or active.practice_type not in ('shooting', 'pointing'):
        return None

    destination = (
        'practice:shooting_practice'
        if active.practice_type == 'shooting'
        else 'practice:pointing_practice'
    )
    label = (
        _("Resume Shooting Practice")
        if active.practice_type == 'shooting'
        else _("Resume Pointing Practice")
    )
    return {
        'priority': PRIORITY_ACTIVE_PRACTICE,
        'url': reverse(destination),
        'label': label,
        'match_type': 'practice',
    }


def resolve_decision_url(request):
    """
    Main entry point. Determines the single best URL the player should
    be sent to right now, based on all available context.

    Returns:
        - An HttpResponseRedirect to the decision-state page, OR
        - A rendered "no matches" / "not logged in" template.
    """
    # Routing must not run global Friendly lifecycle maintenance.
    # Expiration is handled by Friendly lifecycle entry points.
    # ---- Step 1: Resolve player identity from session ----
    codename = request.session.get('player_codename')
    if not codename:
        return render(request, 'pfc_core/my_matches.html', {
            'matches': [],
            'no_login': True,
        })

    player = _session_player(request)
    if player is None:
        return render(request, 'pfc_core/my_matches.html', {
            'matches': [],
            'no_login': True,
        })

    # ---- Step 2: Collect ALL candidate items with decision URLs ----
    # P3 resolves a Mêlée side in Match context. Do not use a global
    # Player.team as an early gate: a Player may have an exact MatchPlayer or
    # MeleeRoundAssignment even when the compatibility projection differs.
    # Score responsibilities are collected first, but everything goes
    # into the same list so priority ordering is the single authority.
    candidates = []

    # 3a. Tournament matches (includes score validation & submission)
    candidates.extend(_resolve_tournament_matches(player))

    # 3b. Friendly games the player is already IN
    candidates.extend(_resolve_friendly_games(player))

    # 3c. A tournament/friendly action always wins over a lingering practice.
    # No extra Practice query during a busy Super Mêlée Smart tap.
    # The automatic match-state JSON poller remains unaffected.
    practice = None
    if not candidates:
        practice = _resolve_active_practice(request)
        if practice:
            candidates.append(practice)

    # A running competition is context, not a new match obligation.
    # Do not offer unrelated practice or nearby games during a round gap.
    if not candidates:
        from .smart_competition import active_competitions
        competitions = active_competitions(player)
        if competitions:
            from .smart_discovery import discovery_page
            return discovery_page(request, codename=codename, player=player,
                                  competitions=competitions)

    # 3d. Location-aware friendly game join (only if no score actions exist)
    #     This is the key safety gate: if the player has ANY score-related
    #     responsibility (priority <= 30), we skip the location shortcut
    #     entirely so they handle their responsibilities first.
    has_score_responsibility = any(
        c['priority'] <= PRIORITY_FRIENDLY_NEEDS_VALIDATION
        for c in candidates
    )
    if not has_score_responsibility and not practice:
        nearby = _resolve_nearby_friendly_games(request, player)
        if nearby:
            candidates.append(nearby)

    # ---- Step 4: Pick highest priority ----
    if not candidates:
        from .smart_discovery import discovery_page
        return discovery_page(request, codename=codename, player=player)

    candidates.sort(key=lambda c: c['priority'])
    best = candidates[0]

    # ---- Step 5: Single match/practice routes directly; actual multi-match
    # choices still use the existing choice screen.
    if len(candidates) == 1:
        return redirect(best['url'])

    # ---- Step 6: Multiple candidates — show best + direct links to all others ----
    # Mark the best candidate so the template can highlight it.
    best['is_recommended'] = True
    others = candidates[1:]
    return render(request, 'pfc_core/router_multi.html', {
        'best': best,
        'others': others,
        'total_count': len(candidates),
        'codename': codename,
        'player': player,
    })


# ---------------------------------------------------------------------------
# Court complex context resolution
# ---------------------------------------------------------------------------
def _get_player_court_complex(request, player):
    """
    Determine the player's current court complex from multiple sources.

    Priority order:
        1. Active billboard presence (AT_COURTS) — real-time "I'm here" signal
        2. Session preference — set when player last created a friendly game
        3. Admin default — settings.FRIENDLY_GAME_DEFAULT_COURT_COMPLEX_ID

    Returns:
        - court_complex_id (int) if found
        - None if no context available
    """
    # Source-aware, time-valid Billboard presence (PR #50).
    codename = request.session.get('player_codename')
    if codename:
        court_complex_id = (
            current_player_court_presence(codename)
            .values_list('court_complex_id', flat=True)
            .first()
        )
        if court_complex_id:
            return court_complex_id

    # 2. Check session preference (set when player created a friendly game)
    pref = request.session.get(SESSION_PREF_COMPLEX_KEY)
    if pref:
        return pref

    # 3. Admin default
    from django.conf import settings
    default = getattr(settings, 'FRIENDLY_GAME_DEFAULT_COURT_COMPLEX_ID', None)
    if default:
        return default

    return None


# ---------------------------------------------------------------------------
# Location-aware friendly game routing (returns a candidate dict, not redirect)
# ---------------------------------------------------------------------------
def _resolve_nearby_friendly_games(request, player):
    """
    Location-aware friendly game routing.

    Determines the player's current court complex from multiple sources
    (in priority order):
        1. Active billboard presence (AT_COURTS) — real-time location
        2. Session preference (preferred_court_complex_id) — last used
        3. Admin default (settings.FRIENDLY_GAME_DEFAULT_COURT_COMPLEX_ID)

    Then looks for joinable FRESH friendly games at that complex that the
    player has NOT yet joined.

    Returns:
        - A candidate dict (with priority + url) if relevant game(s) found
        - None if no nearby joinable fresh games (fall through)

    "Joinable" means:
        - status is WAITING_FOR_PLAYERS or READY
        - the player is NOT already a participant
        - the game is assigned to the player's current court complex
        - the game has freshness_score > 0 (less than 24h old)
    """
    complex_id = _get_player_court_complex(request, player)
    if not complex_id:
        return None

    # Find joinable games at this complex
    joinable_games = list(
        FriendlyGame.objects
        .filter(
            court_complex_id=complex_id,
            status__in=['WAITING_FOR_PLAYERS', 'READY'],
        )
        .exclude(
            players__player=player,
        )
        .distinct()
        .annotate(smart_player_count=Count('players', distinct=True))
        .order_by('-created_at')
    )

    # Filter to fresh games only (freshness_score > 0 means < 24h old)
    fresh_games = [g for g in joinable_games if g.freshness_score > 0]

    if not fresh_games:
        return None

    # Pick the best game to prefill:
    #   1. Game with the most players already joined (most active / most likely the right one)
    #   2. Tie-break: most recently created
    # This ensures we ALWAYS prefill match_number, even when multiple games exist.
    def _game_sort_key(g):
        player_count = g.smart_player_count
        return (-player_count, -g.created_at.timestamp())

    best_game = sorted(fresh_games, key=_game_sort_key)[0]
    return {
        'priority': PRIORITY_FRIENDLY_NEARBY_JOIN,
        'url': join_game_url(best_game),
        'label': _("Join Friendly Game #%(match_number)s") % {'match_number': best_game.match_number},
        'match_type': 'friendly_nearby',
    }


# ---------------------------------------------------------------------------
# Friendly game resolution (games the player is already IN)
# ---------------------------------------------------------------------------
def _resolve_friendly_games(player):
    """Resolve friendly games to their decision-state URLs."""
    candidates = []

    games = FriendlyGame.objects.filter(
        players__player=player
    ).exclude(
        status__in=['COMPLETED', 'CANCELLED', 'EXPIRED']
    ).select_related('result', 'live_scoreboard').distinct()

    for game in games:
        # Check if game needs validation from THIS player
        if game.status == 'PENDING_VALIDATION' and hasattr(game, 'result'):
            try:
                participation = FriendlyGamePlayer.objects.get(
                    game=game, player=player
                )
                result = game.result
                if result.submitted_by_team != participation.team:
                    # Other team submitted → player must validate
                    candidates.append({
                        'priority': PRIORITY_FRIENDLY_NEEDS_VALIDATION,
                        'url': reverse('friendly_games:validate_result',
                                       kwargs={'game_id': game.id}),
                        'label': _("Validate Friendly Game Result"),
                        'match_type': 'friendly',
                    })
                    continue
            except FriendlyGamePlayer.DoesNotExist:
                pass

        if game.status == 'ACTIVE':
            # Route to live scoreboard if available, so player enters live score mode
            try:
                scoreboard = game.live_scoreboard
                active_url = reverse('scoreboard_detail',
                                     kwargs={'scoreboard_id': scoreboard.id})
            except Exception:
                active_url = reverse('friendly_games:game_detail',
                                     kwargs={'game_id': game.id})
            candidates.append({
                'priority': PRIORITY_FRIENDLY_ACTIVE,
                'url': active_url,
                'label': _("Active Friendly Game — Live Score"),
                'match_type': 'friendly',
            })
        elif game.status == 'PENDING_VALIDATION':
            # Player's team already submitted — just info
            candidates.append({
                'priority': PRIORITY_FRIENDLY_WAITING,
                'url': reverse('friendly_games:game_detail',
                               kwargs={'game_id': game.id}),
                'label': _("Waiting for Opponent Validation"),
                'match_type': 'friendly',
            })
        elif game.status in ['READY', 'WAITING_FOR_PLAYERS']:
            candidates.append({
                'priority': PRIORITY_FRIENDLY_SETUP,
                'url': reverse('friendly_games:game_detail',
                               kwargs={'game_id': game.id}),
                'label': _("Friendly Game — Waiting for Players"),
                'match_type': 'friendly',
            })

    return candidates


# ---------------------------------------------------------------------------
# Tournament match resolution
# ---------------------------------------------------------------------------
def _resolve_tournament_matches(player):
    """Resolve a Player's tournament Matches to decision-state URLs.

    P3 candidate discovery includes legacy Team membership, MatchPlayer
    snapshots, and exact-round Mêlée assignments. The authoritative side is
    resolved per Match below; candidate discovery cannot determine a side.
    """
    from matches.melee_roster_resolution import resolve_player_match_side
    from matches.models import MatchPlayer
    from tournaments.models import MeleeRoundAssignment

    candidates = []

    # MatchPlayer is exact-Match membership. Mêlée assignments identify a
    # Round, but do NOT imply that the player belongs to every Match in it.
    # Restrict the assignment to one of the Match's two sides to avoid fetching
    # the entire Round for each Smart click. EXISTS also avoids the row
    # multiplication caused by joining two multi-valued relations.
    player_snapshot = MatchPlayer.objects.filter(
        match_id=OuterRef('pk'), player_id=player.pk,
    )
    player_side_assignment = MeleeRoundAssignment.objects.filter(
        tournament_id=OuterRef('tournament_id'),
        round_id=OuterRef('round_id'),
        player_id=player.pk,
        state=MeleeRoundAssignment.ASSIGNED,
    ).filter(
        Q(team_id=OuterRef('team1_id')) | Q(team_id=OuterRef('team2_id'))
    )

    matches = Match.objects.filter(
        Q(team1_id=player.team_id)
        | Q(team2_id=player.team_id)
        | Exists(player_snapshot)
        | (Q(tournament__is_melee=True) & Exists(player_side_assignment))
    ).exclude(
        status__iexact='completed'
    ).exclude(
        status__iexact='cancelled'
    ).select_related(
        'team1', 'team2', 'tournament', 'round', 'court',
        'result', 'live_scoreboard',
    ).prefetch_related('activations')

    for match in matches:
        status = match.status.lower()
        player_team = resolve_player_match_side(match, player)
        if player_team is None:
            continue
        team_id = player_team.id

        if status == 'active':
            # Check if this team already submitted a result
            try:
                result = match.result
                if result.submitted_by_id == team_id:
                    # We submitted, waiting for opponent to validate
                    candidates.append({
                        'priority': PRIORITY_TOURNAMENT_WAITING_OPPONENT,
                        'url': reverse('match_detail',
                                       kwargs={'match_id': match.id}),
                        'label': _("Waiting for Score Validation"),
                        'match_type': 'tournament',
                    })
                else:
                    # Opponent submitted, we haven't — route to submit
                    candidates.append({
                        'priority': PRIORITY_TOURNAMENT_ACTIVE_SUBMIT,
                        'url': reverse('match_submit_result',
                                       kwargs={'match_id': match.id,
                                               'team_id': team_id}),
                        'label': _("Submit Match Score"),
                        'match_type': 'tournament',
                    })
            except MatchResult.DoesNotExist:
                # No result yet — follow the same flow as friendly games:
                #   1. Pre-game countdown still running → match_detail (countdown page)
                #   2. Countdown over, live scoreboard exists → scoreboard_detail
                #   3. Countdown over, no scoreboard → match_detail (submit from there)
                pregame_over = True
                if match.start_time and match.tournament:
                    pregame_secs = (match.tournament.pregame_countdown_minutes or 3) * 60
                    elapsed = (_tz.now() - match.start_time).total_seconds()
                    if elapsed < pregame_secs:
                        pregame_over = False

                if not pregame_over:
                    # Still in pre-game window — show countdown on match_detail
                    candidates.append({
                        'priority': PRIORITY_TOURNAMENT_ACTIVE_SUBMIT,
                        'url': reverse('match_detail',
                                       kwargs={'match_id': match.id}),
                        'label': _("Match Starting — Find Your Court"),
                        'match_type': 'tournament',
                    })
                else:
                    # Pre-game over — route to live scoreboard if one exists,
                    # otherwise fall back to match_detail (not submit directly)
                    try:
                        scoreboard = match.live_scoreboard
                        if scoreboard.is_active:
                            candidates.append({
                                'priority': PRIORITY_TOURNAMENT_ACTIVE_SUBMIT,
                                'url': reverse('scoreboard_detail',
                                               kwargs={'scoreboard_id': scoreboard.id}),
                                'label': _("Active Match — Live Score"),
                                'match_type': 'tournament',
                            })
                        else:
                            # Scoreboard exists but inactive — go to match_detail
                            # so player can navigate to submit from there
                            candidates.append({
                                'priority': PRIORITY_TOURNAMENT_ACTIVE_SUBMIT,
                                'url': reverse('match_detail',
                                               kwargs={'match_id': match.id}),
                                'label': _("Active Match — Submit Score"),
                                'match_type': 'tournament',
                            })
                    except LiveScoreboard.DoesNotExist:
                        # No live scoreboard — go to match_detail so player
                        # sees the active state and can submit from there
                        candidates.append({
                            'priority': PRIORITY_TOURNAMENT_ACTIVE_SUBMIT,
                            'url': reverse('match_detail',
                                           kwargs={'match_id': match.id}),
                            'label': _("Active Match — Submit Score"),
                            'match_type': 'tournament',
                        })

        elif status == 'waiting_validation':
            # Check who submitted the result
            try:
                result = match.result
                if result.submitted_by_id == team_id:
                    # We submitted — waiting for opponent → info only
                    candidates.append({
                        'priority': PRIORITY_TOURNAMENT_WAITING_OPPONENT,
                        'url': reverse('match_detail',
                                       kwargs={'match_id': match.id}),
                        'label': _("Waiting for Opponent to Validate"),
                        'match_type': 'tournament',
                    })
                else:
                    # Opponent submitted — we need to validate
                    candidates.append({
                        'priority': PRIORITY_TOURNAMENT_WAITING_VALIDATE,
                        'url': reverse('match_validate_result',
                                       kwargs={'match_id': match.id,
                                               'team_id': team_id}),
                        'label': _("Validate Match Score"),
                        'match_type': 'tournament',
                    })
            except MatchResult.DoesNotExist:
                # Status says waiting_validation but no result — edge case
                candidates.append({
                    'priority': PRIORITY_TOURNAMENT_WAITING_VALIDATE,
                    'url': reverse('match_detail',
                                   kwargs={'match_id': match.id}),
                    'label': _("Match Waiting Validation"),
                    'match_type': 'tournament',
                })

        elif status in ('pending_verification', 'pending verification'):
            # Check if OUR team already activated
            our_activation = any(a.team_id == team_id for a in match.activations.all())
            if our_activation:
                candidates.append({
                    'priority': PRIORITY_TOURNAMENT_WAITING_OPPONENT,
                    'url': reverse('match_detail',
                                   kwargs={'match_id': match.id}),
                    'label': _("Waiting for Opponent Activation"),
                    'match_type': 'tournament',
                })
            else:
                candidates.append({
                    'priority': PRIORITY_TOURNAMENT_NEEDS_ACTIVATION,
                    'url': reverse('match_activate',
                                   kwargs={'match_id': match.id, 'team_id': team_id}),
                    'label': _("Select Players & Activate Match"),
                    'match_type': 'tournament',
                })

        elif status == 'pending':
            candidates.append({
                'priority': PRIORITY_TOURNAMENT_PENDING,
                'url': reverse('match_activate',
                               kwargs={'match_id': match.id, 'team_id': team_id}),
                'label': _("Select Players & Start Match"),
                'match_type': 'tournament',
            })

    return candidates


# ---------------------------------------------------------------------------
# List view (fallback — accessible via separate URL)
# ---------------------------------------------------------------------------
def my_matches_list(request):
    """
    Full list view of all active matches. This is the NON-smart version
    that shows everything. Accessible if the user explicitly wants to
    browse all their matches rather than being routed to the top one.
    """
    codename = request.session.get('player_codename')
    if not codename:
        return render(request, 'pfc_core/my_matches.html', {
            'matches': [],
            'no_login': True,
        })

    player = _session_player(request)
    if player is None:
        return render(request, 'pfc_core/my_matches.html', {
            'matches': [],
            'no_login': True,
        })

    # Collect all candidates with their resolved URLs
    candidates = []
    candidates.extend(_resolve_tournament_matches(player))
    candidates.extend(_resolve_friendly_games(player))
    practice = _resolve_active_practice(request)
    if practice:
        candidates.append(practice)
    candidates.sort(key=lambda c: c['priority'])

    return render(request, 'pfc_core/my_matches_list.html', {
        'candidates': candidates,
        'codename': codename,
        'player': player,
        'total_count': len(candidates),
    })


# ---------------------------------------------------------------------------
# JSON endpoint — session-aware "where should I be?" for the universal poller
# ---------------------------------------------------------------------------
from django.http import JsonResponse as _JsonResponse

@require_POST
def resolve_scanned_player_next_url(request):
    """Resolve the scanned player's existing Smart action without changing login identity.

    The shared QR resolver has already verified the physical card and placed its
    codename in this browser session. This endpoint consumes that one-time proof,
    runs the same tournament/friendly Smart candidate functions for the scanned
    player, then returns the existing decision URL with a short-lived signed
    proof scoped to that exact action page.
    """
    # The phone operator must still be in a normal PFC player session. This is
    # authorization for one scanned-player action, not a login or delegation.
    if not request.session.get('player_codename'):
        return JsonResponse({'ok': False, 'error': _("Please log in before scanning a player QR card.")}, status=401)

    scanned_codename = request.session.pop('qr_resolved_codename', None)
    request.session.modified = True
    if not scanned_codename:
        return JsonResponse({'ok': False, 'error': _("No QR scan found. Please scan the player card again.")}, status=400)

    try:
        scanned_pc = PlayerCodename.objects.select_related('player').get(
            codename=scanned_codename.upper()
        )
    except PlayerCodename.DoesNotExist:
        return JsonResponse({'ok': False, 'error': _("The scanned player could not be resolved.")}, status=404)

    scanned_player = scanned_pc.player
    candidates = []
    candidates.extend(_resolve_tournament_matches(scanned_player))
    candidates.extend(_resolve_friendly_games(scanned_player))

    if not candidates:
        return JsonResponse({
            'ok': False,
            'error': _("%(player_name)s has no current actionable match or game.") % {'player_name': scanned_player.name},
        }, status=404)

    candidates.sort(key=lambda candidate: candidate['priority'])
    best = candidates[0]

    from pfc_core.qr_action_auth import issue_qr_action_token
    token = issue_qr_action_token(request, scanned_player, best['url'])
    separator = '&' if '?' in best['url'] else '?'
    action_url = f"{best['url']}{separator}{urlencode({'qr_action': token})}"

    return JsonResponse({
        'ok': True,
        'player_name': scanned_player.name,
        'next_url': action_url,
        'label': best.get('label', ''),
        'match_type': best.get('match_type', ''),
    })


def resolve_next_url(request):
    """
    Pure URL resolver — same logic as resolve_decision_url() but returns
    a JSON response instead of an HttpResponseRedirect/render.

    Used by the universal match-page poller so every participant
    automatically moves to their correct next state whenever the match
    status changes, without duplicating routing rules in page JS.

    Response shape:
        {
            "authenticated": true/false,
            "next_url": "/matches/validate-result/3/12/" | null,
            "label": "Validate Match Score" | null,
            "priority": 10 | null
        }

    The poller compares next_url to window.location.pathname.
    If they differ (and next_url is not null), it navigates there.
    """
    codename = request.session.get('player_codename')
    if not codename:
        return _JsonResponse({'authenticated': False, 'next_url': None, 'label': None, 'priority': None})

    player = _session_player(request)
    if player is None:
        return _JsonResponse({'authenticated': False, 'next_url': None, 'label': None, 'priority': None})

    candidates = []
    candidates.extend(_resolve_tournament_matches(player))
    candidates.extend(_resolve_friendly_games(player))

    has_score_responsibility = any(
        c['priority'] <= PRIORITY_FRIENDLY_NEEDS_VALIDATION
        for c in candidates
    )
    if not has_score_responsibility:
        nearby = _resolve_nearby_friendly_games(request, player)
        if nearby:
            candidates.append(nearby)

    if not candidates:
        return _JsonResponse({'authenticated': True, 'next_url': None, 'label': _("No active matches"), 'priority': None})

    candidates.sort(key=lambda c: c['priority'])
    best = candidates[0]
    return _JsonResponse({
        'authenticated': True,
        'next_url': best['url'],
        'label': best.get('label', ''),
        'priority': best['priority'],
    })
