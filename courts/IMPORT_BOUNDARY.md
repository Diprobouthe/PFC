# PFC-009 — phase 1: staging and venue capability boundary

- Discovery remains the existing `discoverable` setting.
- Operational permission and venue-related community reward permission are separate.
- Legacy/manual CourtComplex rows retain their current behaviour through default-true permission fields. Virtual venues remain subject to the existing special routing and reward rules.
- External sources must be staged using `courts.import_staging.stage_candidate`; it never creates live venues or lanes. A dry run is read-only. Source/ID replays are idempotent; changes require review.
- Before enabling publication: agree a source and its licensing/attribution, review possible duplicates across sources and against existing facilities (including individual lanes vs complexes), represent unknown capacity/amenities accurately, and add an explicit publication service which creates catalogue-only complexes with both permission flags false.
- Do not bulk-create CourtComplex entries from external data yet. Promotion/revocation and effective dates for reward policy require review before enabling imported venues. Audit remaining admin, tournament and invitation selectors before publication.
- No production data was imported in this change.

## Phase 2 — catalogue publication

1. Obtain data from a source whose license and reuse terms have been reviewed.
   Supply a CSV with exact headers `source,external_id,name,latitude,longitude,timezone_name,attribution`
   (decimal degrees with up to six decimal places, IANA timezone; no fabricated
   names, count or rating). `python manage.py stage_courts file.csv` previews;
   `--apply` persists validated staging rows only. A bad/conflicting row rolls
   back the whole file. Max 10,000 rows per file; source-ID reads and inserts
   are batched. The same service is available at Django Admin → Court import
   candidates → Upload reviewed CSV (5 MB upload limit).
2. In Django Admin → Court import candidates, review source/identity/coordinates
   and attribution. Select up to 200 rows and run “Preview / publish selected
   catalogue entries”. The confirmation page shows ready, already published,
   invalid, and potential duplicate rows. Alternatively,
   `python manage.py publish_courts ID [ID ...]` previews exact IDs; `--apply`
   explicitly publishes ready rows. Review results per batch.
3. Publication repeats duplicate checks under a serialized publication lock
   and links each new complex to its immutable staging identity. Existing
   complexes or candidates accepted earlier in a batch within 150 m block
   publication of a possible duplicate. This deliberately conservative check
   can flag separate clubs; close or ambiguous records remain staged for
   manual review. It does not prove that more distant records are distinct.
   No automatic merging, overwriting, or deleting is performed.
4. Published entries: discoverable true, operational/reward flags false,
   no Court rows, unknown amenities/access rating, source attribution in
   description, a generated map link based on coordinates, not provider-supplied
   business data. Turn discovery off to withdraw a catalogue-only entry without
   deleting its ID. Existing operational entries keep their legacy visibility.

Operational promotion, reward effective dates and resolution of ambiguous
duplicates remain separate from this publication release. Do not infer the
physical lane count from zero assigned PFC courts. No dataset is bundled
and no production imports were performed.
