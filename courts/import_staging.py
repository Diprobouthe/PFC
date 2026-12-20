"""Provider-neutral staging only; never creates CourtComplex or Court rows.

Source terms and attribution must be reviewed before obtaining records.
Identical source IDs are idempotent; changed metadata needs explicit review.
Coordinates identify candidates, not verified operational facilities.
"""
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import CourtImportCandidate
from pfc_core.geography import valid_coordinates


def validated_candidate(*, source, external_id, name, latitude, longitude,
                        timezone_name, attribution):
    """Build a validated, unsaved record without querying the database."""
    text_fields = dict(source=source, external_id=external_id, name=name,
                       timezone_name=timezone_name, attribution=attribution)
    if any(not isinstance(value, str) or not value.strip() for value in text_fields.values()):
        raise ValidationError("All source, identity, timezone and attribution fields are required.")
    text_fields = {key: value.strip() for key, value in text_fields.items()}
    try:
        lat, lon = Decimal(str(latitude)), Decimal(str(longitude))
        if not valid_coordinates(float(lat), float(lon)):
            raise ValueError
        ZoneInfo(text_fields["timezone_name"])
    except (ArithmeticError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        raise ValidationError("Valid coordinates and an IANA timezone are required.") from exc
    candidate = CourtImportCandidate(latitude=lat, longitude=lon, **text_fields)
    candidate.full_clean(validate_unique=False, validate_constraints=False)
    return candidate


def same_candidate(existing, candidate):
    return all(getattr(existing, field) == getattr(candidate, field) for field in
               ("name", "latitude", "longitude", "timezone_name", "attribution"))


def stage_candidate(*, source, external_id, name, latitude, longitude,
                    timezone_name, attribution, dry_run=True):
    """Validate one record; default is a database-read-only dry run."""
    candidate = validated_candidate(source=source, external_id=external_id, name=name,
                                    latitude=latitude, longitude=longitude,
                                    timezone_name=timezone_name, attribution=attribution)
    identity = dict(source=candidate.source, external_id=candidate.external_id)
    values = {field: getattr(candidate, field) for field in
              ("name", "latitude", "longitude", "timezone_name", "attribution")}

    def verify(existing):
        if not same_candidate(existing, candidate):
            raise ValidationError("Source record changed; review rather than silently overwrite.")
        return existing, False

    if dry_run:
        existing = CourtImportCandidate.objects.filter(**identity).first()
        return verify(existing) if existing else (candidate, True)
    with transaction.atomic():
        existing, created = CourtImportCandidate.objects.get_or_create(
            **identity, defaults=values,
        )
        return (existing, True) if created else verify(existing)
