# PFC repository guidance

## Public feature documentation

When a change introduces, removes or materially changes a public-facing PFC
capability, review and update the applicable public documentation as part of
the same pull request. Maintain the English, French, Greek and Thai versions
in `pfc_core/public_docs_content.json`, with the same topic coverage and
accurate feature availability. See `docs/PUBLIC_DOCUMENTATION.md` for the
editorial and verification policy.

Document factual capabilities, distinguish implemented and gated functionality
from plans, and never describe a merged change as deployed without production
verification. Do not copy private player data, credentials, or internal
operational records into public pages. Pure internal refactors and bug fixes
that do not change public behavior do not require new documentation.
