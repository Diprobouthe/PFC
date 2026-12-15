"""Venue choice is independent of the Scenario. No legacy default bypass."""
from django.db.models import Count, Q
from courts.models import CourtComplex

VIRTUAL_NAME = "PFC Virtual Courts"


def is_virtual_venue(venue):
    return (venue.name == VIRTUAL_NAME and venue.latitude is None
            and venue.longitude is None)


def is_physical_venue(venue):
    return (venue.name != VIRTUAL_NAME and venue.has_coordinates()
            and -90 <= venue.latitude <= 90 and -180 <= venue.longitude <= 180)


def selectable_venues():
    venues = CourtComplex.objects.annotate(
        available_count=Count("courts", filter=Q(courts__is_available=True)),
        total_count=Count("courts"),
    ).filter(total_count__gt=0).order_by("name", "pk")
    venues = list(venues)
    virtual = [v for v in venues if is_virtual_venue(v)]
    # An ambiguous virtual venue must not be silently selected.
    virtual = virtual if len(virtual) == 1 else []
    return virtual + [v for v in venues if is_physical_venue(v)]


def resolve_venue(raw_id):
    venues = selectable_venues()
    if raw_id in (None, ""):
        return next((v for v in venues if is_virtual_venue(v)), None)
    try:
        venue_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    return next((v for v in venues if v.pk == venue_id), None)
