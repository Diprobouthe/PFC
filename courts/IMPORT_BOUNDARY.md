# PFC-009 — phase 1: staging and venue capability boundary

- Discovery remains the existing `discoverable` setting.
- Operational permission and venue-related community reward permission are separate.
- Legacy/manual CourtComplex rows retain their current behaviour through default-true permission fields. Virtual venues remain subject to the existing special routing and reward rules.
- External sources must be staged using `courts.import_staging.stage_candidate`; it never creates live venues or lanes. A dry run is read-only. Source/ID replays are idempotent; changes require review.
- Before enabling publication: agree a source and its licensing/attribution, review possible duplicates across sources and against existing facilities (including individual lanes vs complexes), represent unknown capacity/amenities accurately, and add an explicit publication service which creates catalogue-only complexes with both permission flags false.
- Do not bulk-create CourtComplex entries from external data yet. Promotion/revocation and effective dates for reward policy require review before enabling imported venues. Audit remaining admin, tournament and invitation selectors before publication.
- No production data was imported in this change.
