# PFC Control Center v1 — implementation boundaries

## Dependency and authentication map

- `pfc_core/urls.py` mounts the original `admin.site.urls` at /admin/. Django's
  authentication and session middleware, login, permission checks, CSRF and
  admin views remain unchanged. The site configuration selects a new index
  template only; the native index is available with /admin/?classic=1.
- The PFC player codename, Google/OTP PFCUser identity and team PIN use separate
  session/identity mechanisms from Django staff login. The PFC menu and footer
  now show the Admin link only for authenticated, active Django staff. No mapping,
  role grant, authentication bridge or superuser promotion is introduced.
- Dashboard navigation derives entirely from the permission-filtered native
  app list. Unclassified registered apps remain reachable under Other
  administration. Record search redirects to existing searchable changelists
  with the native q parameter; it is scoped to one chosen model, not a new
  cross-database search service. With JavaScript disabled, all links still work.
- Court and CourtComplex already have searchable native ModelAdmins. The
  previously plain selectors in venue vouchers, scenario defaults, simple
  tournaments, friendly games, billboard entries, court photos/ratings and
  tournament court assignments now use native paginated autocomplete where
  the operator has target-model view/change permission. Billboard response
  entry selection also gains autocomplete. A staff member without the related
  model permission retains the former select (no new permission requirement).
  No target filtering, model choice validation or FK write path changes.
- Court import upload/publish confirmation, venue eligibility and CB reward
  flags stay as before. Used venue voucher fields remain read-only.
- Tournament, Stage and Poule lifecycle filters, archived team/tournament
  restrictions, automatic round progression, registration voucher bulk
  generation, Mêlée/VS generation and match lifecycle actions are unchanged.
  The Tournament change form only adds a visual parent-first Multi-Stage guide.
  Scenario stage/translation inlines retain their existing behavior.
- Business ownership, PIN handling, representatives, CB ledger permissions,
  certification checks and player auth/OTP administration are untouched.
- The classic index and all existing native form/changelist links remain
  accessible; the new searchable widgets and stage guide are shared between
  index modes. No migrations, third-party packages, new endpoint, data import
  or public feature changes. Internal admin labels are English in v1.

## Regression gate

The PWA navigation workflow runs the new Control Center regression tests
alongside the previous navigation tests and existing match admin lifecycle
safety tests. It checks permitted navigation and search targets, native login,
classic index, guest/player/staff visibility, paginated venue search, fallback
for restricted staff, used-voucher restrictions and the parent-first Stage
workflow. Production static collection remains in the same gate.
