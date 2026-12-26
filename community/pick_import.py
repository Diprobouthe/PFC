"""Create-only import of temporary directory suggestions."""
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from .models import BusinessCategory, Sponsor

FIELDS = {"name", "category", "address", "latitude", "longitude", "duration_days"}

def import_picks(upload, *, apply=False):
    raw = upload.read(1048577)
    if len(raw) > 1048576:
        raise ValidationError("Maximum file size: 1 MB.")
    try:
        rows = json.loads(raw.decode("utf-8-sig"), parse_float=Decimal)
    except (ValueError, UnicodeError) as exc:
        raise ValidationError("Invalid JSON.") from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValidationError("Expected 1–500 business objects.")
    pending, seen = [], set()
    now = timezone.now()
    for i, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or set(row) - FIELDS:
                raise ValueError("Invalid fields.")
            name, address = row.get("name"), row.get("address", "")
            category, days = row.get("category"), row.get("duration_days", 30)
            if not isinstance(name, str) or not name.strip() or not isinstance(address, str):
                raise ValueError("Invalid name or address.")
            name, address = name.strip(), address.strip()
            if category not in BusinessCategory.Key.values:
                raise ValueError("Invalid category.")
            if type(days) is not int or not 1 <= days <= 365:
                raise ValueError("Duration must be 1–365 days.")
            coords = []
            for key, limit in (("latitude", 90), ("longitude", 180)):
                value = row.get(key)
                if value is not None:
                    value = Decimal(str(value))
                    if not value.is_finite() or abs(value) > limit:
                        raise ValueError("Invalid coordinate.")
                    value = value.quantize(Decimal("0.000001"))
                coords.append(value)
            lat, lon = coords
            if (lat is None) != (lon is None):
                raise ValueError("Provide both coordinates or neither.")
            identity = (name.casefold(), address.casefold()) if address else (name.casefold(), lat, lon)
            if identity in seen:
                raise ValueError("Duplicate business location.")
            seen.add(identity)
            obj = Sponsor(name=name, public_address=address, latitude=lat, longitude=lon,
                is_active=False, discoverable=bool(address and lat is not None and lon is not None),
                pick_expires_at=now+timedelta(days=days))
            obj.full_clean(validate_unique=False)
            pending.append((obj, category))
        except (ValueError, TypeError, InvalidOperation, ValidationError) as exc:
            raise ValidationError(f"Row {i}: {exc}") from exc
    created = skipped = unpublished = 0
    try:
        with transaction.atomic():
            for obj, category in pending:
                matches = Sponsor.objects.filter(name__iexact=obj.name)
                if obj.public_address:
                    matches = matches.filter(public_address__iexact=obj.public_address)
                elif obj.latitude is not None:
                    matches = matches.filter(latitude=obj.latitude, longitude=obj.longitude)
                if matches.exists():
                    skipped += 1
                    continue
                created += 1
                unpublished += not obj.discoverable
                if apply:
                    obj.save(force_insert=True)
                    cat, _ = BusinessCategory.objects.get_or_create(key=category)
                    obj.categories.add(cat)
    except IntegrityError as exc:
        raise ValidationError("Import conflict; no rows imported.") from exc
    return {"created": created, "skipped": skipped, "unpublished": unpublished, "applied": apply}
