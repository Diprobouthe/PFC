# Community economy — foundation only

Dormant by default. No player-facing screens, routes, signals, scheduled jobs,
wallet backfill, or production award integration in this PR. No blockchain,
cash redemption, or additional dependency/service.

1 CC = 1000 integer units. Wallet UUIDs and transaction UUIDs are stable.
Every post has a unique event key, source, and balanced journal entries.
The issuer is a negative liability account; money supply is its inverse.
Wallet balances are a transactional cache. Player/escrow balances cannot
be negative. Ledger is append-only by service convention; database admins
can still alter rows. Restrict write access and audit balances before pilot.
The initial policy is seeded without minting credits. Policies are versioned
by convention and should never be edited in place.

The server-side services are not a public authorization boundary. Future
integration must authenticate identities, enforce event eligibility, canonical
daily keys and pilot scope, then call the service only from trusted completion
paths. Initial reward is once per player, even if called with different
source IDs. Replays after policy changes keep the originally posted reward.
No arbitrary transfer or burn endpoint. Reserve/settle/refund use a shared
terminal event key so a task budget cannot be paid or refunded twice.
Settlement must use the frozen roster and terms validated by the future
task workflow. The community dividend uses integer basis points (1000 = 10%).
At settlement of a personally funded task, the full reserved budget goes to
workers and the newly issued dividend goes to Treasury, not to the funder.
Treasury-funded tasks never mint a dividend. Previously completed settlements
remain unchanged. The new destination applies to future settlements, including
already-open tasks. The frozen rate and ledger event key remain unchanged.
Reversals are compensating entries, not deletes; spent balances and task
corrections require a later explicit audit workflow.

All posting services lock the issuer before creating or locking other wallets. Writes are serialized on the issuer row for correctness and simplicity
in the small pilot. Revisit scalability before broader rollout. Database
constraints and PostgreSQL concurrency tests cover duplicate awards and
double spending; the system is not tamper-proof against database operators.

Future integrations: GPS manual check-in once per actual venue-local day
(not client-supplied date); verified completed Friendly (including correct
creator on rematch), verified score submitter/validator; completed guided
practice pack, not an empty or prematurely ended session. Do not change
existing sporting ratings, team memberships, presence or practice rules.
Task Teams must not reuse TeamBuildSession.create_team's player.team mutation.

Run: python manage.py test community --verbosity 2

## Phase 2 — reward integration

Still disabled by default. Activation requires all of:
- COMMUNITY_ECONOMY_ENABLED=true
- COMMUNITY_PILOT_PLAYER_IDS=comma-separated stable Player IDs (not team IDs)
- COMMUNITY_PILOT_START=timezone-aware ISO timestamp
- COMMUNITY_PILOT_TIMEZONE=Europe/Athens (default, shared pilot day boundary)

Do not configure activation until phase 3 is reviewed. Initialize all eligible
wallets explicitly with `python manage.py community_pilot initialize --apply`.
No minting on profile reads. Otherwise first eligible activity grants initial
capital once. The existing private profile shows balance/earned/reinvested.

Rewards use persisted source IDs; daily presence and guided training use a
separate canonical daily event key. Only successful manual verified GPS
presence; only fully verified agreed Friendly results with opposite-side
verified score actors; only individually verified roster participants;
only completed measured guided packs. Rematches use their own game ID/host.
No rewards for tournament matches in this phase.

Callbacks run after commit and catch errors to preserve sporting functionality.
If a process crashes before a callback, or a reward fails, the operator can
inspect source IDs/logs and explicitly replay using
`python manage.py community_pilot presence|friendly|training --source-id ID --apply`
(select one action). No automatic replay queue in this phase. Replays enforce
current pilot scope/start and persisted eligibility. No automatic backfill.
The current roster and pilot timezone should remain fixed for the initial
pilot; changing them can change replay eligibility/daily boundaries.

## Phase 3 — Tasks and crowd reports

Task lifecycle: create and reserve; one task-specific TeamBuildSession claims
the task; accepted invitations freeze a roster; any member submits; initiator
validates/rejects; settle exactly once, equal allocation with integer remainder
distributed by stable Player ID. Initiator is not on the executing team in v0.3.
Declined invitations release the build; the leader can release an unfinished
team. Initiator can cancel before assignment or after deadline if not
submitted. Submitted work can be validated after deadline. No automatic expiry
job; overdue unsubmitted tasks must be cancelled by initiator. No attachments.
Existing Invitation Hub is reused with task context; QR direct-build disabled
for task teams until a dedicated authorization path is implemented.

Crowd reports reward 0.5 CC per eligible new estimate/update with a temporary
15-minute per-player cooldown across courts and a maximum of four rewarded reports per pilot-local day (2 CC at baseline). The source remains an estimate,
not GPS verification. Confirmations are not rewarded yet. Each pilot report
is snapshotted for audit, including unrewarded rapid updates; original
Billboard public display unchanged. Replay: community_pilot crowd --source-id
EVENT_UUID --apply. No automatic replay queue.
Economy remains disabled; do not activate until Market/Treasury and pilot
review. No new sporting rules or team membership changes.

### Additional community rewards

- Third-party scorekeeper: 0.5 CC once per scoreboard and eligible logged-in
  operator, after a real increment through existing Match Tracking delegation.
  The operator must be outside the match roster. No reward per button press.
- Super Mêlée: 3 CC once for the authenticated Simple Creator organizer, only
  after the existing authoritative finalization/history predicate succeeds.
  Anonymous creations and other creation paths do not establish attribution.
- Delegated training: 0.5 CC once per helper and completed measured guided
  pack; at least one of the helper's QR-authorized recorded shots must survive.
  Ordinary/open practice and in-game tracking do not qualify in this version.
- No referee or petA UMP reward. Wallet remains hidden until pilot activation.

HelperEvent retains actual operator attribution and source evidence separately
from the delegated participant. Targeted replay actions: score_helper
(EVENT ID), training_helpers (session UUID), super_melee (tournament ID).

## Phase 4 — Community Market and Treasury

The existing PFC rating Market is unchanged. The new Community Market is
linked from the private wallet and is visible only to the configured pilot.
Django Admin → Community → Market permissions is the authoritative control
for explicitly configured players. Only active Django superusers can grant,
change or revoke a role. Operator is signed QR delivery only; Manager retains
all existing Market/Treasury authority. Separate grant-admin authorization
still applies to CB grants. An explicit No Market privileges record overrides
both legacy environment allowlists; records cannot be deleted in Admin.
Existing environment roles remain effective only for players with no record
and are listed on the Admin screen for migration. All roles require current
pilot eligibility. Changes are logged by Django Admin with actor, timestamp
and role transition. No wallet balances or ledger entries are edited.

Offer manager: title, category, description, CC price, finite remaining stock,
optional photo, optional expiry date, publish/unpublish. Photos are re-encoded
to JPEG and stored via existing media storage. Separate offers for variants
(e.g. clothing sizes). No EUR fields, conversions, cash purchase, checkout,
shipping, automatic voucher issue, or automatic tournament registration.
Purchases are manually fulfilled by the community. One unit per purchase,
confirmed terms and UUID request ID, atomic stock and wallet changes. Order
snapshot preserves price and description. Pending orders can be delivered or
refunded once; delivery is terminal. Refund restores stock and original CC.

Treasury: single pilot institution wallet, treasury:pilot, not a player.
Market purchase credits enter Treasury immediately but remain committed to
possible refunds until delivered. Only uncommitted balance may fund tasks or
be burned. Treasury tasks reuse existing task workflow, no 10% minted bonus;
cancellation refunds Treasury. Manager remains task initiator/validator.
Burn is irreversible, requires confirmation and reason, with actor audit.
All treasury writes use existing ledger issuer lock. Direct generic reversal
of a market purchase or treasury burn is disallowed. Outstanding supply =
players + sponsors + treasury + task escrow. Dashboard reads current balances and pending
orders, not a historical snapshot. No cross-community claims or transfers.

Pilot remains off by default. Before enabling: select roster and managers,
set timezone-aware pilot start, verify media persistence and migration, agree
stock/prices, initialize wallets via existing community_pilot command and run
a real purchase/refund/task test with controlled accounts. No production
configuration changed by this PR.


## Sponsor identity (first package)

Django Admin → Community → Sponsors: active superusers may create, rename
or deactivate a distinct Sponsor. The display name is unique; the stable
primary key owns exactly one Sponsor Wallet provisioned at zero by the Admin
save operation. No Player, login, team, codename, rating or participation
record is created. Wallet ownership is mutually exclusive at database level.
The balance is read-only and the Admin cannot delete the Sponsor. Existing
Admin history records creation and changes.

This package does not permit any Sponsor mint, transfer, redemption or spend.
The common ledger rejects all postings involving Sponsor wallets, including
internal generic postings. Creating a zero-balance wallet is identity setup
and does not create an issuer or ledger transaction. The Treasury summary
includes Sponsor balances for future accounting. Later, separately approved
sponsorship services must define authorization, transaction rules and lift
the posting guard only when appropriate.


## Sponsor Market / partner desk (package 2)
Assign an optional active Sponsor in Market Add Offer. After any purchase the
sponsor association is fixed through the offer editor. Each order records its
sponsor ID and name at purchase. Ordinary offers continue unchanged. Inactive
sponsors are hidden from new purchases; managers can resolve pending orders.
A superuser sets an eight-digit random PIN on the Sponsor admin form. Its
unique UUID link remains stable when the hashed PIN changes. Five failed
attempts lock PIN login for 15 minutes; existing authorized sessions expire
after 12 hours and are invalidated by rotation, revocation or admin
deactivation/reactivation. Shared shop credentials identify the sponsor,
not individual employees. There is no Player login, wallet access or general
Market permission. The same signed five-minute collection QR and shared
scanner are reused; preview and atomic delivery require the matching sponsor
snapshot and a current credential version. The order records the sponsor
that delivered it. Purchase and refund accounting is unchanged; no sponsor
issuance, transfer or burn is introduced. Use HTTPS for the partner link.


## Sponsorship delivery credit (package 3, first step)
A manager sets a separate CB credit per delivered unit on a Sponsor offer.
Purchase snapshots the amount and Sponsor; it only transfers the buyer's
price to Treasury and reserves the refund liability. Confirmation of actual
delivery via the existing QR (or a manager's reasoned manual confirmation)
mints the frozen sponsor credit once in the same transaction as closing the
order. A refund or undelivered promise never issues CB. Existing orders and
offers start at zero credit; there is no retroactive mint. Editing a rate
applies to future purchases only. All other sponsor wallet postings are
blocked, including generic grants/transfers/reversals. No automatic burn,
bulk receipt mint or sponsor spending in this step.


## Community Treasury contributions

Eligible players can see the available community balance and the last 50
treasury entries (amount, reason and timestamp, without private identities).
Authenticated sponsors may contribute their own CB through the partner desk.
Contributions are one-way transfers, not purchases, and require no QR,
deliverable, mint, or financial payment. Each submitted UUID is idempotent.
Sponsor wallets cannot spend in the Market or transfer to personal wallets.
The treasury's pending Market refund liabilities remain unavailable for spending.
General contributions only in this increment; targeted funding and tournament
prizes require their own reservation and final placement integration.


## Tournament prize budgets (version 1)

Scenario creation remains unchanged unless an eligible signed-in player
chooses funded prizes. The personal Wallet is available to members; only
the existing Market manager role can choose the Community Treasury. Reserve
the complete CB pool and any separately selected sponsor product in one
atomic creation. No existing tournaments are backfilled.

For Super Mêlée, distribute the fixed pool by accumulated Great Journey
weights: 3/2/1 podium, 4/7/10 for 3/4/5+ consecutive wins, 6 for top points
and 6 for best win rate (minimum 3 games, at least 80%). Ordinary Mêlée and
team formats use 3:2:1, shared tied places and actual match participants,
not current team affiliations. Missing or ineligible shares return to the
funder; VS and team formats lacking an authoritative supported podium are
not funded in this version. All allocations conserve integer milli-CB.
Sporting finalization and existing organizer rewards are unchanged.
Settlement is an idempotent after-commit projection of finalized history;
an authorized retry is available under Funded tournaments.

A sponsor product is reserved from real stock with frozen terms and issued
to the eligible individual first-place winner as an ordinary single-use
collection QR, without debiting the winner. The reserved CB are burned on
delivery and the existing sponsor credit is minted exactly once. Unfulfilled
prizes refund the original funding source, not the recipient. Cancelled,
archived tournaments release funds/stock through the authorized funding
page; no destructive deletion of financial history is permitted.

Entry remains free or uses the legacy registration system as before.
Direct CB entry fees and organizer revenue/refund escrow are intentionally
not enabled by this PR; all registration paths and payer consent must be
covered by a separate release. No automatic funding request or issuance
covers an underfunded prize; creation fails and rolls back.


## Tournament entry fees (version 1)

Independent of the prize pool. Only newly created Scenario tournaments
with individual registration (Mêlée, Super Mêlée, Tête-à-tête) may have a
positive CB fee in this release. Team-entry and VS remain free/manual;
a future team-entry release must define a consenting payer and fee basis.
A zero fee preserves the existing free registration path. Legacy Scenario
creation vouchers and manual registration vouchers remain independent.

A signed-in player sees the fixed fee and explicitly confirms payment;
registration and ledger reserve commit atomically. Legacy QR delegation,
manual codename sign-in and team sign-in cannot debit a Wallet. Starting
a paid event requires a fully paid roster. Before start, removing a
registration refunds its original payer, and re-registration requires
fresh consent. Swapping paid identities is disallowed.

Entry fees are held separately from the independently funded prize pool.
Upon authoritative completion, proceeds for actual participants go to
the organizer; for Treasury-funded events, proceeds return to the
Treasury. Players without any completed-match participation are refunded.
No additional credits are issued. If the event is cancelled, the authorized
organizer/manager can return all entries and any reserved prize budget in
one transaction. Financial records are retained and cannot be reversed
through generic ledger reversal. No existing tournaments are backfilled.

This implementation is not a determination of the legal status of paid
competitions with prizes. Review applicable rules before production rollout
of paid-entry prize events; no cash settlement or exchange is implemented.


## Tournament check-in (version 1)

The organizer may open check-in for an individual-registration tournament
before team generation. The request first reuses active, same-venue,
GPS-protected manual Billboard presence within the existing two-hour
manual check-in window. Already verified entrants lock automatically and
receive no prompt. Match-generated occupancy and legacy manual rows
without GPS provenance do not qualify.

Only remaining pending entrants receive existing private WebSocket and
opted-in Web Push prompts. A persisted pending roster and open/resume
fallback cover missed delivery; no push is assumed delivered. Resend is
limited to once per minute. Prompts lead to the existing Billboard
I'm here action. Successful GPS-protected Billboard check-in confirms
open same-venue tournament registrations. There is no independent
self-declaration or second GPS endpoint. Raw coordinates are not stored
by this attendance integration.

Any player whose location cannot be verified may be manually accepted
by the organizer, regardless of device or QR-card usage. Silence is not
proof of absence. Only the organizer can explicitly mark an absence
after checking in person. Manual acceptance remains correctable.
GPS confirmation locks the registration against organizer absence,
reset, manual-status changes, pre-start removal and the existing admin
swap action. A player marked absent may still establish GPS attendance
before the draw. GPS is a point-in-time device observation, not
tamper-proof proof of identity or continued presence.

The final roster lock prevents generation with unresolved registrations
and excludes explicitly marked absences before the existing draft.
Absent registrations currently occupy places until the draw; earlier
release of vacant places is a separate workflow. New registrations do
not inherit another registration's check-in record. If no check-in was
opened, the old start path is unchanged. Paid registration removals use
the existing refund hook.

No automatic cancellation charge or no-show penalty is introduced.
An absence record is not a determination of fault. Self-cancellation,
early vacancy release, financial sanctions and individual payments in
team-entry tournaments remain separate work. No continuous location
tracking or location history is added. No existing tournaments are
backfilled.


## Friendly Proof of Contribution (monetary eligibility)
No Friendly-derived CB may be minted unless the final agreed, fully verified
result belongs to a physical CourtComplex (existing has_coordinates predicate)
and at least 15 minutes elapsed from the persisted start to result submission.
Validation delay is not play time. Missing venue/start fails closed. This
covers participation, creator, submission, validation, delegated live score
and Friendly broadcast; scorekeeper issuance moves to final eligibility, with
existing evidence captured as before. Tournament reward paths are unchanged.
No user location re-check, flag, new table, scan, background worker, or change
to scoring/rating. The creation form explains Virtual Courts' ineligibility
immediately, including when it is the only venue. Existing ledger entries are
not reversed or backfilled. Retry uses the same eligibility check and existing
idempotency keys.


## Sponsor owner wallet and General Purpose player sponsorship
Existing partner PINs become staff-only without changing links or QR delivery.
A superuser must provision a different random eight-digit Owner PIN on the
existing Sponsor admin page. Owner unlock requires staff login, lasts 15 minutes,
and uses a separate lockout/version. Staff cannot read balances or make donations.
Owners can return to staff mode or log out. Configure or revoke credentials
without exposing raw PINs. No existing balance is migrated or reissued.

The owner may view cumulative earned, donated and sponsored CB, own history,
and aggregate contributions of active partners, never other balances or
recipient identities. General Purpose sponsorship is opt-in per sponsor
(default OFF pending governance/legal review). Each explicitly confirmed grant
is a single atomic ledger transfer, idempotent by UUID and linked to an immutable
source record. No new credit is minted, no generic sponsor transfer or personal
redemption is introduced. Recipient eligibility is checked server-side.
There is no Athletic restriction, split balance, or enforcement of subsequent
spending in this increment. A general grant can indirectly fund a purchase at the
same sponsor; provenance supports oversight but does not prevent circular funding.
Do not activate the opt-in before that policy and legal review are settled.
