"""Explicit, bounded publication of reviewed external catalogue records."""
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from pfc_core.geography import distance_metres, geographic_candidates, valid_coordinates
from .models import CourtComplex, CourtImportCandidate

MAX_PUBLICATION_BATCH = 200
REVIEW_RADIUS_METRES = 150


@dataclass(frozen=True)
class PublicationResult:
    candidate_id: int
    name: str
    status: str
    detail: str = ""


def _distance(a, b):
    return distance_metres(float(a.latitude), float(a.longitude),
                           float(b.latitude), float(b.longitude))


def _validate(candidate):
    candidate.full_clean(validate_unique=False, validate_constraints=False)
    if not valid_coordinates(float(candidate.latitude), float(candidate.longitude)):
        raise ValidationError("Invalid coordinates.")
    if candidate.name.strip().casefold() == "pfc virtual courts":
        raise ValidationError("Reserved virtual venue name.")
    if not all(getattr(candidate, field).strip() for field in
               ("source", "external_id", "name", "timezone_name", "attribution")):
        raise ValidationError("Identity and attribution are required.")
    try:
        ZoneInfo(candidate.timezone_name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValidationError("Invalid IANA timezone.") from exc


def _nearby(candidate):
    possible = geographic_candidates(
        CourtComplex.objects.all(), float(candidate.latitude),
        float(candidate.longitude), REVIEW_RADIUS_METRES,
    ).only("pk", "name", "latitude", "longitude").order_by("pk")
    return next((venue for venue in possible.iterator(chunk_size=100)
                 if _distance(candidate, venue) <= REVIEW_RADIUS_METRES), None)


def publish_candidates(candidate_ids, *, apply=False):
    """Preview or publish exact IDs. Conflicts stay pending; never merge records.

    Publish operations serialize on the oldest staging row (immutable in admin);
    the duplicate check runs again in the write transaction. No Court rows.
    """
    ids = sorted(set(candidate_ids))
    if not ids or len(ids) > MAX_PUBLICATION_BATCH:
        raise ValidationError(f"Select 1–{MAX_PUBLICATION_BATCH} candidates.")
    with transaction.atomic():
        if apply:
            # One stable lock for concurrent publication batches, including
            # batches with entirely disjoint candidate IDs.
            CourtImportCandidate.objects.order_by("pk").select_for_update().first()
        candidates = list(CourtImportCandidate.objects.filter(pk__in=ids).order_by("pk"))
        if len(candidates) != len(ids):
            raise ValidationError("Candidate selection changed; preview again.")
        results, accepted = [], []
        for candidate in candidates:
            def result(status, detail=""):
                results.append(PublicationResult(candidate.pk, candidate.name, status, detail))

            if candidate.published_complex_id:
                result("already_published", str(candidate.published_complex_id))
                continue
            try:
                _validate(candidate)
            except ValidationError as exc:
                result("invalid", "; ".join(exc.messages))
                continue
            nearby = _nearby(candidate)
            if nearby:
                result("review_duplicate", f"Existing venue #{nearby.pk}: {nearby.name}")
                continue
            # Simulate within-batch conflicts in preview without writing rows.
            prior = next((v for v in accepted if _distance(candidate, v) <= REVIEW_RADIUS_METRES), None)
            if prior:
                result("review_duplicate", f"Selected candidate #{prior.pk}: {prior.name}")
                continue
            if apply:
                venue = CourtComplex.objects.create(
                    name=candidate.name, description=candidate.attribution,
                    latitude=candidate.latitude, longitude=candidate.longitude,
                    timezone_name=candidate.timezone_name,
                    google_maps_url=f"https://www.google.com/maps/search/?api=1&query={candidate.latitude},{candidate.longitude}",
                    discoverable=True, operational_enabled=False,
                    community_rewards_enabled=False, public_accessibility=None,
                    has_shadow_daytime=None, has_night_lighting=None,
                )
                candidate.published_complex = venue
                candidate.published_at = timezone.now()
                candidate.save(update_fields=["published_complex", "published_at"])
                result("published", str(venue.pk))
            else:
                result("ready")
            accepted.append(candidate)
        return results
