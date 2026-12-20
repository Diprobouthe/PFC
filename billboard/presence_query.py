"""Canonical read-only current AT_COURTS presence.

A real, recent Friendly at the same physical venue can extend an existing
presence without changing the historical check-in or awarding another CB.
Explicit departure (is_active=False) always wins.
"""
from datetime import timedelta

from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from billboard.models import BillboardEntry


def _friendly_evidence(now):
    # Imported lazily: Friendly expiration imports the presence writer.
    from friendly_games.expiration import MAX_STARTED_MINUTES
    from friendly_games.models import FriendlyGamePlayer

    lifetime = timedelta(minutes=MAX_STARTED_MINUTES)
    window = timedelta(hours=2)
    # Associate only a presence close to the start of this actual game,
    # never an arbitrary historical row for the same player.
    participants = FriendlyGamePlayer.objects.filter(
        player__codename_profile__codename=OuterRef("codename"),
        game__court_complex_id=OuterRef("court_complex_id"),
        game__court_complex__operational_enabled=True,
        game__court_complex__latitude__isnull=False,
        game__court_complex__longitude__isnull=False,
        game__started_at__gte=OuterRef("created_at") - lifetime,
        game__started_at__lte=OuterRef("created_at") + window,
    ).filter(game__started_at__lte=now).filter(
        Q(game__status="ACTIVE", game__started_at__gte=now-lifetime)
        | Q(
            game__status__in=("PENDING_VALIDATION", "COMPLETED"),
            game__result__submitted_at__gte=now-window,
            game__result__submitted_at__lte=now,
        ) & Q(game__result__submitted_at__gte=F("game__started_at"))
          & Q(game__result__submitted_at__lte=F("game__started_at")+lifetime)
    )
    # No extension for virtual games, abandoned games, or delayed validation
    # of an old result. Submission is the physical-play endpoint, not validation.
    return Q(created_at__gte=now-window-lifetime-window) & Q(Exists(participants))


def current_presence(qs=None, *, now=None):
    """Apply one definition to display, routing and live occupancy counts."""
    now = now or timezone.now()
    if qs is None:
        qs = BillboardEntry.objects.all()
    manual_cutoff = now - timedelta(hours=2)
    game_cutoff = now - timedelta(hours=6)
    normal = (
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    ) & (
        Q(presence_source__in=(BillboardEntry.PRESENCE_SOURCE_FRIENDLY,
                               BillboardEntry.PRESENCE_SOURCE_MATCH),
          created_at__gte=game_cutoff)
        | Q(presence_source=BillboardEntry.PRESENCE_SOURCE_MATCH,
            game_ref__startswith="tournament:", expires_at__isnull=False)
        | Q(presence_source=BillboardEntry.PRESENCE_SOURCE_POST_GAME,
            expires_at__isnull=False)
        | Q(presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
            created_at__gte=manual_cutoff)
        | Q(presence_source__isnull=True, created_at__gte=manual_cutoff)
    )
    return qs.filter(action_type="AT_COURTS", is_active=True, court_complex__operational_enabled=True).filter(
        normal | _friendly_evidence(now)
    ).order_by("-created_at")


def current_court_presence(court_complex):
    return current_presence(BillboardEntry.objects.filter(court_complex=court_complex))


def current_player_court_presence(codename):
    return current_presence(BillboardEntry.objects.filter(codename=codename))
