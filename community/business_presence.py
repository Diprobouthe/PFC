"""Business Presence uses the same durable entry and daily CB reward as courts."""
from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from billboard.models import BillboardEntry
from billboard.presence_query import current_business_presence, daily_presence_counts
from friendly_games.models import PlayerCodename
from pfc_core.geography import distance_metres, valid_coordinates
from pfc_core.qr_utils import verify_player_token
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
    # Match the two-hour presence window, without touching sporting presence.
    BillboardEntry.objects.filter(codename=profile.codename, action_type="AT_BUSINESS",
                                   is_active=True).update(is_active=False, updated_at=timezone.now())
    entry = BillboardEntry.objects.create(codename=profile.codename, action_type="AT_BUSINESS",
        business=business, business_checkin_id=data["nonce"], business_checkin_access_version=access.version,
        presence_source=BillboardEntry.PRESENCE_SOURCE_PARTNER,
        location_verification=BillboardEntry.LOCATION_VERIFICATION_PARTNER, is_anonymous=True)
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
    return {"total": len(latest), "names": names, "own_current": bool(own),
            "own_anonymous": own.is_anonymous if own else True}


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


def aggregate_stats(business):
    """Owner-only aggregates, not individual visit records or raw coordinates."""
    try:
        zone = ZoneInfo(business.timezone_name or settings.COMMUNITY_PILOT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError, AttributeError):
        zone = timezone.get_current_timezone()
    today = timezone.localdate(timezone=zone)
    start = today - timedelta(days=6)
    rows = business.presence_entries.filter(action_type="AT_BUSINESS",
        created_at__gte=timezone.now()-timedelta(days=8))
    counts = daily_presence_counts(rows, zone, start, today)
    by_day = {row["day"]: row for row in counts}
    return [dict(day=day, visits=by_day.get(day, {}).get("visits", 0),
                 unique_visitors=by_day.get(day, {}).get("unique_visitors", 0))
            for day in (today-timedelta(days=i) for i in range(7))]
