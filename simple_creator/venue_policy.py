"""Venue choice is independent of the Scenario. No legacy default bypass."""
from django.db.models import Count, Exists, OuterRef, Q
from courts.models import CourtComplex

VIRTUAL_NAME = "PFC Virtual Courts"
VENUE_PAGE_SIZE = 12


def is_virtual_venue(venue):
    return (venue.name == VIRTUAL_NAME and venue.latitude is None
            and venue.longitude is None)


def is_physical_venue(venue):
    return (venue.name != VIRTUAL_NAME and venue.allows_physical_operation()
            and -90 <= venue.latitude <= 90 and -180 <= venue.longitude <= 180)


def _with_courts():
    return CourtComplex.objects.filter(Exists(
        CourtComplex.courts.through.objects.filter(courtcomplex_id=OuterRef("pk"))
    ), operational_enabled=True)


def _with_counts(venues):
    return venues.annotate(
        available_count=Count("courts", filter=Q(courts__is_available=True)),
        total_count=Count("courts"),
    )


def physical_venues():
    return _with_courts().exclude(name=VIRTUAL_NAME).filter(
        latitude__range=(-90, 90), longitude__range=(-180, 180)
    )


def virtual_venue():
    # An ambiguous virtual venue must not be silently selected.
    venues = list(_with_counts(_with_courts().filter(
        name=VIRTUAL_NAME, latitude__isnull=True, longitude__isnull=True
    )).order_by("pk")[:2])
    return venues[0] if len(venues) == 1 else None


def venue_payload(venue):
    return {"id": venue.pk, "name": venue.name,
            "is_virtual": is_virtual_venue(venue),
            "available_count": venue.available_count}


def venue_page(request):
    from pfc_core.directory import directory_context

    page = directory_context(
        request, physical_venues(), search_fields=("name", "description", "timezone_name"),
        page_size=VENUE_PAGE_SIZE,
    )["page_obj"]
    # Aggregate court capacity only for the selected page, not the catalogue.
    ids = [v.pk for v in page.object_list]
    by_id = {v.pk: v for v in _with_counts(CourtComplex.objects.filter(pk__in=ids))}
    return {"venues": [venue_payload(by_id[pk]) for pk in ids if pk in by_id],
            "page": page.number, "has_next": page.has_next(),
            "has_previous": page.has_previous()}


def resolve_venue(raw_id):
    if raw_id in (None, ""):
        return virtual_venue()
    try:
        venue_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    if not 0 < venue_id <= 2**63 - 1:
        return None
    venue = _with_counts(_with_courts().filter(pk=venue_id)).first()
    if venue is None:
        return None
    if is_virtual_venue(venue):
        unique = virtual_venue()
        return unique if unique and unique.pk == venue.pk else None
    return venue if is_physical_venue(venue) else None
