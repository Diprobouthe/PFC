"""One validated CSV staging path for the management command and admin."""
import csv
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from .import_staging import validated_candidate, same_candidate
from .models import CourtImportCandidate

FIELDS = {"source", "external_id", "name", "latitude", "longitude", "timezone_name", "attribution"}
MAX_CSV_BYTES = 5 * 1024 * 1024
STAGE_BATCH_SIZE = 200


def stage_csv(stream, *, apply=False):
    """Validate before bulk staging; a conflicting row rolls back the file."""
    seen = {}
    unchanged = 0
    reader = csv.DictReader(stream)
    if set(reader.fieldnames or []) != FIELDS or len(reader.fieldnames) != len(FIELDS):
        raise ValidationError("CSV headers must be: " + ", ".join(sorted(FIELDS)))
    for index, row in enumerate(reader, 2):
        if index > 10001:
            raise ValidationError("Maximum 10,000 records per file.")
        if None in row or any(value is None for value in row.values()):
            raise ValidationError(f"Row {index}: malformed CSV.")
        try:
            candidate = validated_candidate(**row)
        except ValidationError as exc:
            raise ValidationError(f"Row {index}: {'; '.join(exc.messages)}") from exc
        key = (candidate.source, candidate.external_id)
        if key in seen:
            if not same_candidate(seen[key][1], candidate):
                raise ValidationError(f"Row {index}: conflicting duplicate source ID.")
            unchanged += 1
            continue
        seen[key] = (index, candidate)

    by_source = defaultdict(list)
    for index, candidate in seen.values():
        by_source[candidate.source].append((index, candidate))
    pending = []
    try:
        with transaction.atomic():
            for source, entries in by_source.items():
                for offset in range(0, len(entries), STAGE_BATCH_SIZE):
                    group = entries[offset:offset + STAGE_BATCH_SIZE]
                    existing = {v.external_id: v for v in CourtImportCandidate.objects.filter(
                        source=source, external_id__in=[v.external_id for _, v in group]
                    )}
                    for index, candidate in group:
                        prior = existing.get(candidate.external_id)
                        if prior is None:
                            pending.append(candidate)
                        elif not same_candidate(prior, candidate):
                            raise ValidationError(f"Row {index}: source record changed; manual review required.")
                        else:
                            unchanged += 1
            if apply:
                CourtImportCandidate.objects.bulk_create(pending, batch_size=STAGE_BATCH_SIZE)
    except IntegrityError as exc:
        # A concurrent staging action may have inserted a source ID after
        # review; never overwrite it or publish partial data.
        raise ValidationError("Staging conflict; preview the file again.") from exc
    return len(pending), unchanged
