"""Business Presence uses the same durable entry and daily CB reward as courts."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone as utc_timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models.functions import Trim
from django.utils import timezone

from billboard.models import BillboardEntry
from billboard.arrival_services import active_arrivals, close_arrivals
from billboard.presence_query import (MANUAL_PRESENCE_WINDOW, current_business_presence,
    daily_presence_counts, distinct_players_by_bucket)
from friendly_games.models import PlayerCodename
from pfc_core.geography import distance_metres, valid_coordinates
from pfc_core.qr_utils import verify_player_token
from courts.proximity import resolve_presence_venue, presence_venue_id
from .integration import pilot_config, schedule_reward
from .models import Sponsor
from .partner_access import require_partner_access
from .services import EconomyError

SALT = "community.business-presence.v1"
MAX_AGE = 120


def enabled(business):
    return bool(business.is_active and business.discoverable and business.presence_enabled
                and business.public_address.strip() and business.latitude is not None
                and business.longitude is not None
                and valid_coordinates(float(business.latitude), float(business.longitude)))


def presence_candidates():
    """Only administrators' published, enabled physical pilot businesses."""
    return Sponsor.objects.filter(is_active=True, discoverable=True, presence_enabled=True,
        latitude__range=(-90, 90), longitude__range=(-180, 180)).annotate(
        presence_address=Trim("public_address")).exclude(presence_address="")


def _require_enabled(business):
    if not enabled(business):
        raise EconomyError("Business Presence is unavailable")


def _eligible(player_id):
    config = pilot_config(player_id=player_id)
    return bool(config and player_id in config[0] and config[1] <= timezone.now())


def preview(access, token):
    access = require_partner_access(access.pk, access.version)
    _require_enabled(access.sponsor)
    if not isinstance(token, str) or len(token) > 160 or not token.isascii():
        raise EconomyError("Invalid Player QR")
    player_id = verify_player_token(token)
    if not player_id or not _eligible(player_id):
        raise EconomyError("Invalid Player QR")
    profile = PlayerCodename.objects.select_related("player").filter(player_id=player_id).first()
    if not profile:
        raise EconomyError("Invalid Player QR")
    confirmation = signing.dumps({"access": access.pk, "version": access.version,
        "business": access.sponsor_id, "player": player_id, "nonce": str(uuid4())}, salt=SALT)
    return profile.player.name, confirmation


@transaction.atomic
def confirm(access, confirmation, latitude, longitude):
    access = require_partner_access(access.pk, access.version, lock=True)
    business = Sponsor.objects.select_for_update().get(pk=access.sponsor_id)
    _require_enabled(business)
    try:
        if not isinstance(confirmation, str) or len(confirmation) > 2048:
            raise ValueError
        data = signing.loads(confirmation, salt=SALT, max_age=MAX_AGE)
        if (data["access"], data["version"], data["business"]) != (access.pk, access.version, business.pk):
            raise ValueError
        lat, lon = float(latitude), float(longitude)
        radius = float(getattr(settings, "PFC_FRIENDLY_COURT_PROXIMITY_METERS", 200))
        if not valid_coordinates(lat, lon) or distance_metres(
                lat, lon, float(business.latitude), float(business.longitude)) > radius:
            raise ValueError
    except (signing.BadSignature, ValueError, TypeError, KeyError, OverflowError):
        raise EconomyError("Invalid, expired or out-of-range check-in")
    profile = PlayerCodename.objects.select_for_update().filter(player_id=data["player"]).first()
    if not profile or not _eligible(profile.player_id):
        raise EconomyError("Player is not eligible")
    old = BillboardEntry.objects.filter(business_checkin_id=data["nonce"]).first()
    if old:
        # A retry cannot re-open a departed visit or create another reward.
        return old
    return _record_presence(business, profile, anonymous=True,
        source=BillboardEntry.PRESENCE_SOURCE_PARTNER,
        verification=BillboardEntry.LOCATION_VERIFICATION_PARTNER,
        business_checkin_id=data["nonce"], business_checkin_access_version=access.version)


@transaction.atomic
def confirm_self(business, codename, *, latitude, longitude, accuracy, anonymous=True, venue_confirmed=False):
    """Same GPS resolver as courts; lock and recheck venue before recording."""
    business = Sponsor.objects.select_for_update().get(pk=business.pk)
    _require_enabled(business)
    profile = PlayerCodename.objects.select_for_update().filter(codename=codename).first()
    if not profile or not _eligible(profile.player_id):
        raise EconomyError("Player is not eligible")
    selected, assessment = resolve_presence_venue(
        latitude=latitude, longitude=longitude, reported_accuracy=accuracy,
        include_businesses=True, confirmed_venue_id=presence_venue_id(business) if venue_confirmed else None)
    if selected != business or not assessment or not assessment.allowed:
        raise EconomyError("Business check-in could not be verified")
    existing = current_business_presence(business).filter(codename=profile.codename).first()
    if existing:
        if existing.is_anonymous != anonymous:
            BillboardEntry.objects.filter(pk=existing.pk).update(is_anonymous=anonymous)
        return existing
    return _record_presence(business, profile, anonymous=anonymous,
        source=BillboardEntry.PRESENCE_SOURCE_MANUAL, verification=assessment.outcome)


def _record_presence(business, profile, *, anonymous, source, verification, **partner_fields):
    """Shared writer for verified player and partner arrivals (venue/player locked)."""
    # Match the two-hour presence window, without touching sporting presence.
    BillboardEntry.objects.filter(codename=profile.codename, action_type="AT_BUSINESS",
                                   is_active=True).update(is_active=False, updated_at=timezone.now())
    entry = BillboardEntry.objects.create(codename=profile.codename, action_type="AT_BUSINESS",
        business=business, presence_source=source, location_verification=verification,
        is_anonymous=anonymous, **partner_fields)
    now = timezone.now()
    close_arrivals(_active_plans(business, profile.codename).filter(
        arrival_at__gte=now-timedelta(hours=2), arrival_at__lte=now+timedelta(hours=2)), arrived=True, now=now)
    schedule_reward("presence", entry.pk)
    return entry


def public_context(business, player=None):
    if not enabled(business):
        return None
    own_code = (PlayerCodename.objects.filter(player=player).values_list("codename", flat=True).first()
                if player else None)
    latest = {}
    for entry in current_business_presence(business):
        latest.setdefault(entry.codename, entry)
    visible = [code for code, entry in latest.items() if not entry.is_anonymous]
    names = list(PlayerCodename.objects.filter(codename__in=visible).order_by("player__name")
                 .values_list("player__name", flat=True))
    own = latest.get(own_code)
    now = timezone.now()
    zone = business_zone(business)
    plans = list(_active_plans(business).filter(arrival_at__gte=now-timedelta(hours=2))
                 .order_by("arrival_at", "pk"))
    named = {p.codename: p.player.name for p in PlayerCodename.objects.select_related("player")
             .filter(codename__in=[plan.codename for plan in plans if not plan.is_anonymous])}
    own_plan = next((p for p in plans if p.codename == own_code), None)
    return {"total": len(latest), "names": names, "own_current": bool(own),
            "own_anonymous": own.is_anonymous if own else True,
            "can_plan": bool(own_code), "going_total": len(plans),
            "plans": [{"arrival": p.arrival_at.astimezone(zone).strftime("%d/%m %H:%M"),
                       "name": named.get(p.codename) if not p.is_anonymous else None}
                      for p in plans if not p.is_anonymous],
            "own_plan": own_plan.arrival_at.astimezone(zone).strftime("%d/%m %H:%M") if own_plan else None,
            "local_today": now.astimezone(zone).date().isoformat(),
            "default_date": (now+timedelta(minutes=30)).astimezone(zone).date().isoformat(),
            "local_max_date": (now.astimezone(zone).date()+timedelta(days=7)).isoformat(),
            "local_time": (now+timedelta(minutes=30)).astimezone(zone).strftime("%H:%M"),
            "zone": str(zone)}


@transaction.atomic
def change_own_presence(business, player, action):
    profile = PlayerCodename.objects.select_for_update().filter(player=player).first()
    if not profile or action not in ("leave", "anonymous", "named"):
        raise EconomyError("Invalid presence action")
    rows = current_business_presence(business).filter(codename=profile.codename)
    if action == "leave":
        rows.update(is_active=False, updated_at=timezone.now())
    else:
        rows.update(is_anonymous=(action == "anonymous"), updated_at=timezone.now())


def business_zone(business):
    try:
        return ZoneInfo(business.timezone_name or settings.COMMUNITY_PILOT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError, AttributeError):
        return timezone.get_current_timezone()


def aggregate_stats(business):
    """Owner-only aggregates, not individual visit records or raw coordinates."""
    zone = business_zone(business)
    today = timezone.localdate(timezone=zone)
    start = today - timedelta(days=6)
    rows = business.presence_entries.filter(action_type="AT_BUSINESS",
        created_at__gte=timezone.now()-timedelta(days=8))
    counts = daily_presence_counts(rows, zone, start, today)
    by_day = {row["day"]: row for row in counts}
    return [dict(day=day, visits=by_day.get(day, {}).get("visits", 0),
                 unique_visitors=by_day.get(day, {}).get("unique_visitors", 0))
            for day in (today-timedelta(days=i) for i in range(7))]



def advanced_stats(business):
    """Owner-facing 30-day aggregates, never visitor identities or locations.

    Returning visitors have recorded visits on at least two local dates.
    Presence time is an estimate capped at the existing two-hour window.
    A recorded check-in is not evidence that someone stayed for that duration.
    """
    now = timezone.now()
    zone = business_zone(business)
    today = now.astimezone(zone).date()
    start = datetime.combine(today-timedelta(days=29), datetime.min.time(), tzinfo=zone)
    rows = business.presence_entries.filter(action_type="AT_BUSINESS",
        created_at__gte=start, created_at__lte=now).order_by()
    days = defaultdict(set)
    visits = 0
    seconds = 0
    for code, created, updated, active in rows.values_list("codename", "created_at", "updated_at", "is_active"):
        days[code].add(created.astimezone(zone).date())
        visits += 1
        end = min(now, created+MANUAL_PRESENCE_WINDOW, now if active else updated)
        seconds += max(0, (end-created).total_seconds())
    hours = distinct_players_by_bucket(rows, zone, lambda dt: dt.hour)
    return {
        "visits": visits, "unique_visitors": len(days),
        "returning_visitors": sum(len(visited_days)>1 for visited_days in days.values()),
        "estimated_presence_hours": round(seconds/3600, 1),
        "average_presence_minutes": round(seconds/60/visits) if visits else 0,
        "hourly": [{"hour": f"{h:02d}:00", "visitors": len(hours.get(h, ()))} for h in range(24)],
    }


def _active_plans(business, codename=None):
    rows = active_arrivals(business=business, action_type="GOING_TO_BUSINESS")
    return rows.filter(codename=codename) if codename else rows


@transaction.atomic
def plan_visit(business, player, *, mode, date_value=None, time_value=None, anonymous=True):
    # Same lock order as QR confirmation: venue, then player.
    business = Sponsor.objects.select_for_update().get(pk=business.pk)
    _require_enabled(business)
    profile = PlayerCodename.objects.select_for_update().filter(player=player).first()
    if not profile:
        raise EconomyError("Player is not registered")
    now = timezone.now()
    zone = business_zone(business)
    if mode == "plus30":
        arrival = now + timedelta(minutes=30)
    elif mode == "manual":
        try:
            local = datetime.strptime(f"{date_value} {time_value}", "%Y-%m-%d %H:%M").replace(tzinfo=zone)
            arrival = local.astimezone(utc_timezone.utc)
            if arrival.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            raise EconomyError("Invalid local arrival time")
    else:
        raise EconomyError("Invalid arrival mode")
    if arrival < now or arrival > now+timedelta(days=7):
        raise EconomyError("Arrival must be in the next seven days")
    close_arrivals(_active_plans(business, profile.codename), now=now)
    local = arrival.astimezone(zone)
    return BillboardEntry.objects.create(codename=profile.codename, business=business,
        action_type="GOING_TO_BUSINESS", arrival_at=arrival, scheduled_date=local.date(),
        scheduled_time=local.strftime("%H:%M"), is_anonymous=anonymous)


@transaction.atomic
def cancel_visit(business, player):
    business = Sponsor.objects.select_for_update().get(pk=business.pk)
    _require_enabled(business)
    profile = PlayerCodename.objects.select_for_update().filter(player=player).first()
    if not profile:
        raise EconomyError("Player is not registered")
    close_arrivals(_active_plans(business, profile.codename))


def public_usage(business):
    """Same distinct-visitor buckets as courts, excluding today and small groups."""
    _require_enabled(business)
    zone = business_zone(business)
    today = timezone.localdate(timezone=zone)
    end = datetime.combine(today, datetime.min.time(), tzinfo=zone)
    rows = business.presence_entries.filter(action_type="AT_BUSINESS", created_at__lt=end)
    rows_30 = rows.filter(created_at__gte=end-timedelta(days=30))
    rows_56 = rows.filter(created_at__gte=end-timedelta(days=56))
    def privacy_count(n):
        return n if n >= 3 else None
    def bucket(qs, fn):
        return distinct_players_by_bucket(qs, zone, fn)
    hours = bucket(rows_30, lambda dt: dt.hour)
    days = bucket(rows_30, lambda dt: dt.weekday())
    weeks = bucket(rows_56, lambda dt: (dt.date()-timedelta(days=dt.weekday())).isoformat())
    def total(qs):
        return privacy_count(qs.order_by().values("codename").distinct().count())
    return {"ok": True, "current": current_business_presence(business).order_by().values("codename").distinct().count(),
            "total_7d": total(rows.filter(created_at__gte=end-timedelta(days=7))),
            "total_30d": total(rows_30),
            "hourly": [{"label": f"{h:02d}:00", "count": privacy_count(len(hours.get(h, ())))} for h in range(24)],
            "daily": [{"day": d, "count": privacy_count(len(days.get(d, ())))} for d in range(7)],
            "weekly": [{"date": week, "count": privacy_count(len(weeks.get(week, ())))}
                       for week in sorted(weeks)]}
