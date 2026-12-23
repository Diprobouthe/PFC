"""Shared transitions of court and business Going declarations."""
from django.utils import timezone
from .models import BillboardEntry


def active_arrivals(**venue_and_player):
    return BillboardEntry.objects.filter(is_active=True,
        going_status=BillboardEntry.GOING_STATUS_ACTIVE, **venue_and_player)


def close_arrivals(rows, *, arrived=False, now=None):
    now = now or timezone.now()
    status = BillboardEntry.GOING_STATUS_ARRIVED if arrived else BillboardEntry.GOING_STATUS_CANCELED
    timestamp_field = "arrived_at" if arrived else "canceled_at"
    return rows.update(going_status=status, is_active=False, updated_at=now,
                       **{timestamp_field: now})
