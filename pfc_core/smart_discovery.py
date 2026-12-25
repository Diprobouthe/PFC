"""Explicit Smart tap fallback; never called by the match poller."""
import json
from datetime import timedelta

from django.core.cache import cache
from community.models import Sponsor
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from billboard.presence_query import current_presence
from community.business_views import _published_businesses
from courts.models import CourtComplex
from friendly_games.models import FriendlyGame
from friendly_games.join_codes import join_game_url
from tournaments.models import Tournament
from .geography import local_discovery, nearby_discovery
from .nearby_views import coarse_coordinates
from .smart_router import _session_player

LIMIT = 5
RADIUS_METRES = 5000


def decorate_business(row):
    photo = row.pop("public_photo", "")
    row["photo_url"] = (Sponsor._meta.get_field("public_photo").storage.url(photo)
                        if photo and not row.get("pick_expires_at") else "")
    return row


def _build_public_business_list(day):
    # Rotate a bounded public list daily, without a random sort or user tracking.
    qs = _published_businesses().order_by("pick_expires_at", "pk").values("id", "name", "public_address", "pick_expires_at", "public_photo")
    count = qs.count()
    offset = day.toordinal() % count if count else 0
    rows = list(qs[offset:offset + LIMIT])
    if len(rows) < min(count, LIMIT):
        rows += list(qs[:min(count, LIMIT) - len(rows)])
    return [decorate_business(row) for row in rows]


def public_business_list():
    # Shared public data only. A new date selects a new list on demand.
    # No scheduled refresh; the previous date's key expires automatically.
    day = timezone.now().date()
    key = f"smart-discovery:public-businesses:v3:{day.isoformat()}"
    rows = cache.get_or_set(key, lambda: _build_public_business_list(day), timeout=86400)
    now = timezone.now()
    return [row for row in rows if not row.get("pick_expires_at") or row["pick_expires_at"] > now]


def discovery_page(request, *, codename, player):
    from .smart_competition import active_competitions
    competitions = active_competitions(player)
    player_id = getattr(player, 'pk', player)
    from .smart_preferences import GROUPS
    from .smart_review_prompt import review_prompt
    from teams.models import PlayerProfile
    preferences = PlayerProfile.objects.filter(player_id=player_id).values_list("smart_preferences", flat=True).first() or {}
    return render(request, "pfc_core/smart_discovery.html", {
        "preference_groups": GROUPS,
        "review_prompt": None if competitions else review_prompt(player),
        "competitions": competitions,
        "preferences": preferences,
        "businesses": public_business_list(),
        "matches": [],
        "total_count": 0,
        "codename": codename,
        "player": player,
    })


@never_cache
@require_POST
def discovery_search(request):
    player = _session_player(request)
    if player is None:
        return JsonResponse({"ok": False}, status=401)
    try:
        if len(request.body) > 2048:
            raise ValueError
        payload = json.loads(request.body)
        lat, lon = coarse_coordinates({k: payload[k] for k in ("latitude", "longitude")})
        explicit = payload.get("suggest") is True
    except (ValueError, KeyError, TypeError, OverflowError):
        return JsonResponse({"ok": False}, status=400)
    business_qs = _published_businesses()
    businesses, _ = local_discovery(business_qs, lat, lon, RADIUS_METRES, fields=("pick_expires_at", "experience_profile", "public_photo", "public_description"))
    courts, _ = local_discovery(CourtComplex.objects.filter(
        discoverable=True, operational_enabled=True), lat, lon, RADIUS_METRES)
    if not courts:
        courts, _ = nearby_discovery(CourtComplex.objects.filter(
            discoverable=True, operational_enabled=True), lat, lon, RADIUS_METRES)
    from teams.models import PlayerProfile
    from .smart_matching import match_experience
    from .smart_learning import effective_preferences
    from community.models import SmartPrediction
    profile = PlayerProfile.objects.filter(player=player).values("smart_preferences", "smart_learned").first() or {}
    declared = profile.get("smart_preferences", {})
    preferences = effective_preferences(declared, profile.get("smart_learned", {}))
    from django.core import signing
    from .smart_calibration import expected_enjoyment
    offset = profile.get("smart_learned", {}).get("_calibration", {}).get("offset", 0.0)
    distance_weight = preferences.get("distance", 1)
    if type(distance_weight) is not int or distance_weight not in (1, 2, 3):
        distance_weight = 1
    from .smart_benefits import eligible_partners
    from community.models import BusinessCategory
    from collections import defaultdict
    categories = defaultdict(list)
    for sponsor_id, key in Sponsor.objects.filter(pk__in=[r["id"] for r in businesses]).values_list("pk", "categories__key"):
        if key:
            categories[sponsor_id].append(key)
    benefits = eligible_partners(player, [r["id"] for r in businesses if not r["pick_expires_at"]])
    for row in businesses:
        row["categories"] = [{"key": k, "label": str(BusinessCategory.Key(k).label)} for k in sorted(categories[row["id"]])]
        row["has_benefit"] = row["id"] in benefits
        row["benefit_weight"] = preferences.get("benefits", 1)
        experience = row.pop("experience_profile")
        utility, coverage = match_experience(preferences, experience)
        if explicit:
            row["prediction_token"] = signing.dumps({
                "player": getattr(player, "pk", player), "sponsor": row["id"],
                "utility": utility, "coverage": coverage,
                "snapshot": {"preferences": preferences, "experience": experience},
            }, salt="smart-impression-v1", compress=True)
        row["match_utility"] = expected_enjoyment(utility, offset)
        row["match_coverage"] = coverage
        row["distance_weight"] = distance_weight
        decorate_business(row)
        row["is_pick"] = bool(row.pop("pick_expires_at"))
        row["url"] = reverse("community:business_detail", args=[row["id"]])
    ids = [row["id"] for row in courts]
    now = timezone.now()
    counts = dict(current_presence(now=now).filter(court_complex_id__in=ids)
                  .order_by().values("court_complex_id")
                  .annotate(n=Count("codename", distinct=True))
                  .values_list("court_complex_id", "n"))
    venues = {row["id"]: row for row in courts}
    for row in courts:
        row["count"] = counts.get(row["id"], 0)
        row["url"] = reverse("court_complex_detail", args=[row["id"]])
    games = FriendlyGame.objects.filter(
        court_complex_id__in=ids, status__in=["WAITING_FOR_PLAYERS", "READY"],
        created_at__gt=now-timedelta(hours=24), created_at__lte=now,
    ).exclude(players__player=player).distinct().order_by("-created_at")[:LIMIT]
    friendlies = [{"name": str(game.match_number), "url": join_game_url(game),
                   "latitude": venues[game.court_complex_id]["latitude"],
                   "longitude": venues[game.court_complex_id]["longitude"]}
                  for game in games]
    # Promote upcoming or current events with registration capacity.
    tournaments = []
    events = Tournament.objects.filter(
        is_active=True, is_archived=False, end_date__gte=now,
        courts__courtcomplex__pk__in=ids,
    ).order_by("pk").values("id", "name", "courts__courtcomplex__pk").distinct()[:50]
    from tournaments.models import MeleePlayer, TournamentTeam
    from tournaments.vs_utils import is_vs_tournament
    event_ids = {event["id"] for event in events}
    event_models = Tournament.objects.in_bulk(event_ids)
    melee_counts = dict(MeleePlayer.objects.filter(tournament_id__in=event_ids).values("tournament_id").annotate(n=Count("pk")).values_list("tournament_id", "n"))
    team_counts = dict(TournamentTeam.objects.filter(tournament_id__in=event_ids).values("tournament_id").annotate(n=Count("pk")).values_list("tournament_id", "n"))
    active_team_counts = dict(TournamentTeam.objects.filter(tournament_id__in=event_ids, is_active=True).values("tournament_id").annotate(n=Count("pk")).values_list("tournament_id", "n"))
    for event in events:
        t = event_models[event["id"]]
        if t.is_melee:
            if t.melee_teams_generated or (t.max_participants is not None and melee_counts.get(t.pk, 0) >= t.max_participants):
                continue
        elif (t.max_teams is not None and team_counts.get(t.pk, 0) >= t.max_teams) or (is_vs_tournament(t) and active_team_counts.get(t.pk, 0) >= 2):
            continue
        venue = venues[event["courts__courtcomplex__pk"]]
        tournaments.append({"id": event["id"], "name": event["name"],
                            "url": reverse("tournament_detail", args=[event["id"]]),
                            "latitude": venue["latitude"], "longitude": venue["longitude"]})
    return JsonResponse({"ok": True, "businesses": businesses,
                         "courts": [row for row in courts if row["count"]], "play_courts": courts,
                         "friendlies": friendlies, "tournaments": tournaments})

@never_cache
@require_POST
def save_preferences(request):
    from django.db import transaction
    from teams.models import Player, PlayerProfile
    from .smart_preferences import KEYS
    player = _session_player(request)
    if player is None:
        return JsonResponse({"ok": False}, status=401)
    try:
        if len(request.body) > 2048:
            raise ValueError
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {"key", "value"}:
            raise ValueError
        key, value = data["key"], data["value"]
        if not isinstance(key, str) or key not in KEYS or (value is not None and (type(value) is not int or value not in (1, 2, 3))):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False}, status=400)
    with transaction.atomic():
        Player.objects.select_for_update().get(pk=player.pk)
        profile, _ = PlayerProfile.objects.get_or_create(player=player)
        answers = dict(profile.smart_preferences)
        if value is None:
            answers.pop(key, None)
        else:
            answers[key] = value
        profile.smart_preferences = answers
        profile.save(update_fields=["smart_preferences"])
    return JsonResponse({"ok": True})


@never_cache
@require_POST
def record_impressions(request):
    from django.core import signing
    from community.models import SmartPrediction
    player = _session_player(request)
    if player is None:
        return JsonResponse({"ok": False}, status=401)
    try:
        if len(request.body) > 32768:
            raise ValueError
        tokens = json.loads(request.body)
        if not isinstance(tokens, list) or not 1 <= len(tokens) <= LIMIT:
            raise ValueError
        rows = []
        for token in tokens:
            data = signing.loads(token, salt="smart-impression-v1", max_age=300)
            if data["player"] != player.pk:
                raise ValueError
            rows.append(SmartPrediction(player=player, sponsor_id=data["sponsor"],
                day=timezone.localdate(), version=1, utility=data["utility"],
                coverage=data["coverage"], snapshot=data["snapshot"]))
    except (ValueError, TypeError, KeyError, signing.BadSignature):
        return JsonResponse({"ok": False}, status=400)
    allowed = set(_published_businesses().filter(pk__in=[r.sponsor_id for r in rows]).values_list("pk", flat=True))
    SmartPrediction.objects.bulk_create([r for r in rows if r.sponsor_id in allowed], ignore_conflicts=True)
    return JsonResponse({"ok": True})
