from django.shortcuts import render
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.cache import never_cache
from pfc_core.geography import local_discovery, valid_coordinate_rows
from pfc_core.nearby_views import coarse_coordinates
from teams.utils import get_team_info_from_session
from teams.models import PlayerProfile
from billboard.analytics_utils import get_current_occupancy, get_total_current_occupancy
from billboard.presence_prefs import UserPresencePrefs
from courts.models import CourtComplex
from friendly_games.court_utils import SESSION_PREF_COMPLEX_KEY
from matches.live_score_queries import active_scoreboards
import requests
import json


HOME_WEATHER_CACHE_KEY = 'pfc:home-weather:current:v1'
HOME_WEATHER_LAST_SUCCESS_CACHE_KEY = 'pfc:home-weather:last-success:v1'
HOME_WEATHER_REFRESH_LOCK_KEY = 'pfc:home-weather:refresh-lock:v1'
HOME_WEATHER_CACHE_SECONDS = 60 * 60
HOME_WEATHER_LAST_SUCCESS_SECONDS = 24 * 60 * 60
HOME_WEATHER_REFRESH_LOCK_SECONDS = 15


def _fetch_home_weather():
    """Fetch and normalize the supplementary Home weather payload.

    The helper is deliberately called only by ``home_weather`` after Home has
    rendered. A malformed upstream payload is treated the same as an upstream
    request failure so callers can safely return cached last-success data.
    """
    response = requests.get(
        'https://api.open-meteo.com/v1/forecast',
        params={
            'latitude': 37.9908,
            'longitude': 23.7383,
            'current': 'temperature_2m,weather_code,wind_speed_10m',
            'timezone': 'Europe/Athens',
        },
        timeout=5,
    )
    response.raise_for_status()
    current = response.json().get('current')
    if not isinstance(current, dict) or current.get('temperature_2m') is None:
        raise ValueError('Open-Meteo response did not include a current temperature.')

    weather_descriptions = {
        0: ('Clear sky', '☀️'),
        1: ('Mainly clear', '🌤️'),
        2: ('Partly cloudy', '⛅'),
        3: ('Overcast', '☁️'),
        45: ('Foggy', '🌫️'),
        48: ('Foggy', '🌫️'),
        51: ('Light drizzle', '🌦️'),
        53: ('Moderate drizzle', '🌦️'),
        55: ('Dense drizzle', '🌧️'),
        61: ('Slight rain', '🌧️'),
        63: ('Moderate rain', '🌧️'),
        65: ('Heavy rain', '🌧️'),
        71: ('Slight snow', '🌨️'),
        73: ('Moderate snow', '🌨️'),
        75: ('Heavy snow', '❄️'),
        95: ('Thunderstorm', '⛈️'),
    }
    try:
        weather_code = int(current.get('weather_code', -1))
        temperature = round(float(current['temperature_2m']))
    except (TypeError, ValueError) as exc:
        raise ValueError('Open-Meteo returned invalid current weather values.') from exc

    description, icon = weather_descriptions.get(weather_code, ('Unknown', '🌡️'))
    return {
        'temperature': temperature,
        'description': description,
        'icon': icon,
        'wind_speed': round(float(current.get('wind_speed_10m') or 0)),
        'updated_at': timezone.now().isoformat(),
    }


@require_GET
def home_weather(request):
    """Return cached Home weather without making the Home document wait.

    One request may refresh an expired cache entry. Concurrent callers receive
    the most recent successful payload (or a neutral unavailable result), which
    prevents a burst of Home visits from issuing duplicate Open-Meteo requests.
    """
    weather = cache.get(HOME_WEATHER_CACHE_KEY)
    if weather:
        return JsonResponse({'weather': weather, 'stale': False})

    last_success = cache.get(HOME_WEATHER_LAST_SUCCESS_CACHE_KEY)
    if not cache.add(
        HOME_WEATHER_REFRESH_LOCK_KEY,
        True,
        timeout=HOME_WEATHER_REFRESH_LOCK_SECONDS,
    ):
        return JsonResponse({'weather': last_success, 'stale': bool(last_success)})

    try:
        weather = _fetch_home_weather()
    except (requests.RequestException, TypeError, ValueError):
        return JsonResponse({'weather': last_success, 'stale': bool(last_success)})

    cache.set(HOME_WEATHER_CACHE_KEY, weather, timeout=HOME_WEATHER_CACHE_SECONDS)
    cache.set(
        HOME_WEATHER_LAST_SUCCESS_CACHE_KEY,
        weather,
        timeout=HOME_WEATHER_LAST_SUCCESS_SECONDS,
    )
    return JsonResponse({'weather': weather, 'stale': False})


def _resolve_home_court_complex(request, prefs):
    """
    Resolve which CourtComplex to show on the home page for the current user.

    Priority chain (highest → lowest):
      1. Player's last-used court complex from UserPresencePrefs (billboard history).
      2. Session-stored preferred_court_complex_id (set when user picks a court
         for a friendly game or billboard entry).
      3. None → caller falls back to all-courts aggregate.

    Returns (CourtComplex | None, source_label: str)
    """
    # 1. Billboard prefs (most reliable — updated every time a BillboardEntry is saved)
    if prefs and prefs.last_court_complex_id and prefs.last_court_complex.operational_enabled:
        return prefs.last_court_complex, 'prefs'

    # 2. Session preference (set by friendly game / court selection)
    pref_complex_id = request.session.get(SESSION_PREF_COMPLEX_KEY)
    if pref_complex_id:
        try:
            cc = CourtComplex.objects.get(pk=pref_complex_id, operational_enabled=True)
            return cc, 'session'
        except CourtComplex.DoesNotExist:
            pass

    return None, 'none'


def _get_home_live_scoreboards():
    """Count in SQL and fetch only three scoreboards for the Home summary."""
    qs = active_scoreboards()
    total = qs.count()
    preview = list(qs.select_related(
        'tournament_match__team1',
        'tournament_match__team2',
        'friendly_game',
    )[:3]) if total else []
    return total, preview


def _home_presence_prompt(request, player, prefs, here_available):
    """Fixed-size config; no venue catalogue or device location in Home."""
    codename = request.session.get("player_codename")
    if not player or not codename or not here_available:
        return None
    from billboard.presence_query import current_player_court_presence, MANUAL_PRESENCE_WINDOW
    from billboard.models import BillboardEntry
    from community.business_presence import presence_candidates
    # Like court hints, don't repeatedly prompt during an active presence.
    active_business = BillboardEntry.objects.filter(codename=codename.upper(), action_type="AT_BUSINESS",
        business__in=presence_candidates(), is_active=True,
        created_at__gte=timezone.now()-MANUAL_PRESENCE_WINDOW, created_at__lte=timezone.now()).exists()
    return {
        "player_id": player.pk,
        "radius": float(settings.PFC_FRIENDLY_COURT_PROXIMITY_METERS),
        "eligible": not active_business and not current_player_court_presence(codename.upper()).exists(),
        "show_name": not bool(prefs and prefs.last_anonymous_choice),
    }


@never_cache
@require_POST
def home_presence_candidates(request):
    """Read-only, coarse local venue lookup after the browser user's opt-in.

    No player position, check-in or preference is written by this endpoint.
    Keep exact coordinates and reported accuracy in the browser until confirm.
    """
    from pfc_core.session_utils import CodenameSessionManager, TeamPinSessionManager
    codename = CodenameSessionManager.get_logged_in_codename(request)
    if not codename or not TeamPinSessionManager.get_player_by_codename(codename):
        return JsonResponse({"ok": False}, status=401)
    if len(request.body) > 1024:
        return JsonResponse({"ok": False}, status=400)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {"latitude", "longitude"}:
            raise ValueError
        latitude, longitude = coarse_coordinates(data)
    except (ValueError, KeyError, TypeError, OverflowError):
        return JsonResponse({"ok": False}, status=400)
    # The existing hint uses radius + min(accuracy, radius), at most 2*radius.
    rows, truncated = local_discovery(
        CourtComplex.objects.filter(operational_enabled=True), latitude, longitude,
        2 * float(settings.PFC_FRIENDLY_COURT_PROXIMITY_METERS),
    )
    from community.business_presence import presence_candidates
    from pfc_core.geography import DISCOVERY_LIMIT, distance_metres
    businesses, business_truncated = local_discovery(presence_candidates(), latitude, longitude,
        2 * float(settings.PFC_FRIENDLY_COURT_PROXIMITY_METERS))
    # Preserve the numeric legacy court id; the shared Home UI uses the typed key.
    for row in rows:
        row["venue_id"] = f"court:{row['id']}"
    for row in businesses:
        row["venue_id"] = f"business:{row['id']}"
    rows.extend(businesses)
    rows.sort(key=lambda row: (distance_metres(latitude, longitude, row["latitude"], row["longitude"]), row["venue_id"]))
    truncated = truncated or business_truncated or len(rows) > DISCOVERY_LIMIT
    return JsonResponse({"ok": True, "venues": rows[:DISCOVERY_LIMIT], "truncated": truncated})


def home(request):
    """Render the Welcome Screen using existing profile, presence, and live-score data."""
    from pfc_core.session_utils import SessionManager

    # Resolve identity once for Home and the auth context processor.
    session_context = SessionManager.get_session_context(request)
    request._pfc_home_session_context = session_context
    logged_in_player = session_context.get('logged_in_player')
    # The team-only card is not rendered when a player card is present.
    team_info = None if logged_in_player else get_team_info_from_session(request)
    codename = request.session.get("player_codename")
    here_prefs = UserPresencePrefs.get_for_codename(codename) if codename else None

    # ── At-Courts count ──────────────────────────────────────────────────────
    # Use the canonical get_current_occupancy() from analytics_utils so the
    # home page count is always consistent with the Billboard and Analytics
    # views. The source of truth is BillboardEntry lifecycle (is_active),
    # not a date guard.
    home_court_complex, court_source = _resolve_home_court_complex(request, here_prefs)

    if home_court_complex is not None:
        currently_at_courts = get_current_occupancy(home_court_complex)
        at_courts_court_name = home_court_complex.name
    else:
        # No court context — preserve the existing aggregate fallback.
        currently_at_courts = get_total_current_occupancy()
        at_courts_court_name = None

    # ── Existing player profile data ─────────────────────────────────────────
    # Context processors resolve the logged-in Player from the codename session.
    # The separate profile query avoids an exception when legacy players do not
    # yet have an optional PlayerProfile record.
    home_player_profile = None
    home_player_team = None

    if logged_in_player:
        home_player_profile = PlayerProfile.objects.filter(player_id=logged_in_player.pk).first()
        home_player_team = logged_in_player.team

    # Same manual check-in defaults as Billboard; no location check on GET.
    here_available = bool(codename and valid_coordinate_rows(CourtComplex.objects.filter(operational_enabled=True)).exists())
    if codename and not here_available:
        from community.business_presence import presence_candidates
        here_available = presence_candidates().exists()
    presence_prompt = _home_presence_prompt(request, logged_in_player, here_prefs, here_available)
    live_count, live_preview = _get_home_live_scoreboards()
    context = {
        'home_here_show_name': not bool(here_prefs and here_prefs.last_anonymous_choice),
        'home_here_available': here_available,
        'team_info': team_info,
        'currently_at_courts': currently_at_courts,
        'at_courts_court_name': at_courts_court_name,
        'home_court_complex': home_court_complex,
        'court_source': court_source,
        'home_player_profile': home_player_profile,
        'home_player_team': home_player_team,
        'home_live_scoreboards': live_preview,
        'home_live_count': live_count,
        'home_presence_prompt': presence_prompt,
    }

    return render(request, 'home.html', context)


@login_required
def dashboard(request):
    """View for the user dashboard"""
    return render(request, 'dashboard.html')


@require_http_methods(["GET"])
def check_team_session(request):
    """
    API endpoint to check the current team session data.
    Used by the frontend to detect team changes and update autofill.

    The ``in_melee_assignment`` flag tells the client whether it should run
    fast 10-second polling (True = player is inside an active Mêlée/Super
    Mêlée dynamic assignment window) or stop recurring polling (False).
    """
    team_pin = request.session.get('team_pin')
    team_name = request.session.get('team_name')
    team_id = request.session.get('team_id')
    is_active = request.session.get('team_session_active', False)
    in_melee_assignment = request.session.get('in_melee_assignment', False)

    # P4 assignment-based Mêlée resolves each Player against the exact Match
    # roster. It must never revive the obsolete 10-second Team-session poll,
    # including from a stale in_melee_assignment flag left in an old session.
    # Retain that poll only for a Player in an actually live legacy-transferred
    # Mêlée, which is the sole flow that still changes Team session identity.
    if in_melee_assignment:
        player_id = request.session.get('player_id')
        from tournaments.models import Tournament

        in_melee_assignment = bool(
            player_id
            and Tournament.objects.filter(
                is_melee=True,
                melee_roster_mode=Tournament.MELEE_ROSTER_MODE_LEGACY,
                melee_players__player_id=player_id,
                matches__status__in=[
                    'pending',
                    'pending_verification',
                    'active',
                    'waiting_validation',
                ],
            ).exists()
        )

    return JsonResponse({
        'success': True,
        'data': {
            'is_logged_in': is_active and team_pin is not None,
            'team_pin': team_pin,
            'team_name': team_name,
            'team_id': team_id,
            # True  → client keeps fast 10-second polling active.
            # False → client stops recurring polling (no loop for ordinary users).
            'in_melee_assignment': in_melee_assignment,
        }
    })
