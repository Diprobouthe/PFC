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
task workflow. Bonus issuance uses integer basis points (1000 = 10%).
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
