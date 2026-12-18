# GHOST Phase 6 — User-scoped persistence and task history

**Current status, 19 December 2026 — implementation complete, acceptance provisional.**
The operator approved the Phase 6 checkpoint and deferred natural session expiry
until before public deployment. Step 9 lists outstanding live security evidence.
Earlier status notes are historical. See the [proposed Phase 7 roadmap](PHASE7.md).

## Approved roadmap

1. Scope and architecture preparation.
2. Supabase connection verification and secure configuration.
3. Database schema, migrations and row-level security.
4. User authentication and session ownership.
5. Persistent assignment and execution history.
6. Dashboard history and historical result retrieval.
7. Secure artifact persistence and retrieval.
8. Restart safety, duplicate prevention and recovery boundaries.
9. Integrated acceptance testing and GitHub checkpoint.

## Step 1 — Preparation complete

Reuse AgentState, WorkflowResult, the dashboard session and existing
artifact integrity checks. Store minimal, sanitised, owner-scoped records.
History must never grant approval or trigger automatic execution.

## Step 2 — Configuration and connection verified

The operator confirmed a healthy Free plan project. GHOST's existing
load_settings() loaded SUPABASE_URL and SUPABASE_KEY as masked values
matching the local .env file. The URL matched the hosted HTTPS format
and the key had the publishable prefix. Git ignores .env and does not
track it. Never use a privileged key for this client.

The installed Supabase Python SDK 2.34.2 supplied the project Auth URL
and publishable key for a one-time check via its configured HTTP client.
Two read-only GET requests to /auth/v1/settings used TLS, a 12-second
timeout, no redirects, no retries, no session persistence and no token
refresh. The keyless control returned HTTP 401. The same endpoint with
the publishable key returned HTTP 200 and the expected settings object.
Only statuses and validation flags were reported. No credentials or
response payloads were recorded in the report.

This verifies project connectivity and gateway acceptance of the key.
It does not verify database access, user sign-in, row-level security or
storage permissions. No tables, migrations, users or buckets were created.
No automatic startup probe was added.

All four offline configuration tests passed with
`.venv/bin/python -B -m pytest -q tests/test_config.py`.
Usage was two Supabase requests, zero Gemini and zero Tavily requests.
No dependency or billing changes. Step 3 awaits explicit approval.

## Step 3A — History schema prepared locally, unapplied

Migration for review [20261216000100_assignment_history.sql](../supabase/migrations/20261216000100_assignment_history.sql).
One transaction creates four public tables. No app code uses them yet.

| Table | Stored information and relationships |
| --- | --- |
| ghost_assignments | Auth owner, execution UUID reused from submission, selected employee and creation time. The owner and execution ID form the primary key. A recent-history index supports listing by owner. |
| ghost_outcomes | At most one terminal outcome per assignment with workflow status, task counts, elapsed milliseconds and recording time. |
| ghost_verifications | Final check per outcome and task UUID, status and optional invocation and evidence UUIDs. A pass requires both references. |
| ghost_artifacts | One verified output per task, identified by owner and artifact UUID. A composite foreign key requires a matching passed check. Metadata includes format, byte count, SHA-256 and creation time. |

The design assumes the current single output per document task. Composite
keys include ownership throughout. Deleting an Auth user cascades through
their history. No storage objects are managed by this migration.

### Access and trust boundaries

The migration revokes default client grants and enables RLS on all four
tables. Only authenticated owners with an explicit false is_anonymous
claim can read their rows. Missing claims fail closed. Submission inserts
accept only execution_id and employee_id. The database derives owner_id
from auth.uid() and verifies it against auth.users. Clients cannot reassign
ownership, update or delete rows or write verification or outcome claims.
A trusted result writer still needs design and authorisation in a later
step. Administrative and RLS-bypassing roles are outside this client boundary.

This is a minimal assignment index. No raw objective, prompts, arguments,
provider responses, logs, credentials, tokens, filenames, file paths,
approval records or runnable snapshots are stored. An assignment row alone
does not prove execution. Neither history nor an evidence UUID can authorise
a tool, resume, approval or download. Future code must verify ownership and
current permissions independently and recheck file integrity. Reuse the same
submission UUID on retry and claim it before dispatch. Uniqueness alone
cannot prevent duplicate external actions or detect a new UUID for the same work.

### Later application through Supabase SQL Editor

1. Wait for explicit approval. Review the entire migration and confirm the
   intended GHOST project, existing table names, default privileges and
   user-deletion behaviour. Stop on a naming conflict.
2. After approval only, use the project's SQL Editor to run the entire file
   once, including BEGIN and COMMIT. Do not run fragments or overwrite an
   existing schema. Record the migration filename and result separately
   for future migration tracking. On error stop and inspect transaction
   state before any retry.
3. Inspect the resulting constraints, indexes, grants, RLS flags and policies.
   Privileged SQL Editor reads cannot demonstrate user isolation.
4. Separately validate with real restricted roles and two test owners.
   Verify own submission and read access, anonymous and missing-claim
   denial, other-owner invisibility, owner spoofing and reassignment denial,
   denied client writes to derived records and duplicate submission rejection.
   In an isolated database test fixture, check cross-owner child references,
   non-passed artifact links and invalid size or digest rejection. Confirm
   the intended permanent-user JWT claim is present before integrating the UI.

### Offline validation

Run `.venv/bin/python -m pytest -q tests/test_history_schema.py`.
Nine static contract checks passed for policy text, grants, allowed columns,
owner-bound keys, uniqueness and model constraints. They do not parse or
execute PostgreSQL or establish effective database permissions. Live SQL
application and database-enforced RLS verification remain pending.

The full offline suite passed 532 tests, including the nine static checks.
Pip check passed. No live provider or Supabase calls were made in Step 3A.

## Step 3B — Complete · migration applied and metadata verified

The Step 3A SQL was reviewed unchanged. No blocking defect was identified
in the transaction, PostgreSQL syntax, grants, policy predicates or key
relationships by inspection. This assumes a standard Supabase project with
auth.users, auth.uid(), auth.jwt(), anon and authenticated. The initial review was offline. See the subsequent application record below. Ten offline static tests passed, including
a new check that the separate inspection script targets catalog metadata.
No provider calls, schema changes or new dependencies were needed.

### Manual application procedure (already performed, do not repeat)

1. In Supabase Dashboard open the GHOST project. Confirm the intended
   project and that the four public table names and ghost_assignments_recent
   are unused. Stop on any collision. Auth user deletion cascades to history.
2. Open SQL Editor and a new query. Copy the complete contents of
   [the migration](../supabase/migrations/20261216000100_assignment_history.sql),
   from the initial comment through the final commit. Review and run once
   with no partial selection. No credentials go into the editor.
3. Record the filename and success message. If it fails, stop and report
   the sanitised error. Do not drop tables or rerun automatically. On
   success confirm application before proceeding to verification.

### Prepared post-application checks

The separate [read-only checks](../supabase/verification/phase6_history_readonly.sql)
belong outside the migrations folder. After confirmation, use a new SQL
Editor query for each numbered SELECT. Stop on any discrepancy.

1. Four tables, RLS enabled on all. Forced RLS is not requested. Neither
   client role should own a table.
2. All constraints validated. Expect four primary keys, four cascading
   foreign keys including the Auth link, two additional unique constraints
   and the migration's value checks. Inspect the owner and task columns.
3. Seven indexes including the recent-history index and six key indexes.
4. Five authenticated policies only. Each SELECT uses owner equality and
   the non-anonymous claim. Assignment INSERT repeats both in WITH CHECK.
5. Eight client-role/table combinations. Only can_read and any_read for
   authenticated should be true. All other boolean values should be false.
6. Only authenticated may insert execution_id and employee_id on assignments.
   Review unexpected inherited privileges before enabling application access.

### Future trusted writer and integration gate

The publishable key and a user's session alone cannot prove a workflow ran.
Keep derived writes disabled until a trusted server can verify the caller,
bind the owner and execution to a server-held run, and persist its actual
terminal result. A future dedicated least-privilege writer should have
only the access required for finalisation, with narrowly scoped database
policies or a restricted transaction function unavailable to browser roles.
Keep its authority server-side. Never accept client-supplied verification
flags, evidence references, owner IDs or artifact hashes as proof. Validate
task counts, invocation links and verified file digests against the run.
Write the outcome, final proofs and artifacts atomically. Treat identical
replays as already recorded and reject mismatched duplicates. Do not rerun
tools on a persistence failure. No such writer or permission is created here.

Effective isolation remains unverified. Later test two permanent users
in separate sessions, with trusted fixtures for derived rows. Test own
reads, filtering by another user's known IDs, same execution UUID under
different owners, duplicate submissions per owner, owner spoofing,
reassignment, deletion, fabricated results and direct child writes.
Test logged-out and anonymous sign-ins and missing claims separately.
Use isolated constraint tests to distinguish foreign-key rejection from
client privilege denial. An administrative SQL Editor session can bypass RLS.

See [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html),
[privilege checks](https://www.postgresql.org/docs/current/functions-info.html)
and [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security).

### Application record — 17 December 2026

The operator reported “Success. No rows returned” for the migration and
successful execution of all six catalog queries. Queries 1, 2, 3 and 6 are operator-reported. Queries 4 and 5 were
checked directly from the complete CSV exports in Downloads. No exports
were copied into the repository and no database requests were made.

| Query | Accepted evidence |
| --- | --- |
| 1 | Four expected tables with RLS enabled. Query 5 also excludes effective table ownership for both client roles. |
| 2 | All 22 constraints reported validated. Count matches four primary keys, four foreign keys, two unique constraints and 12 checks. Live definitions were not independently inspected. |
| 3 | All seven expected indexes reported present. |
| 4 | All five rows and seven columns matched the migration, including policy names, role, command, mode and full expressions. |
| 5 | All eight distinct role/table combinations and all 88 Boolean values matched expectations. |
| 6 | Only authenticated may insert employee_id and execution_id on ghost_assignments. |

### Final CSV review

All five policies are PERMISSIVE and target authenticated only. Each
table has one SELECT policy with the owner and explicit non-anonymous
conditions in USING. Only ghost_assignments has an INSERT policy, with
both conditions in WITH CHECK. The unused expression in each row is null.
PostgreSQL formatting, aliases and text casts preserve the intended checks.

All anon flags were false. For authenticated, only can_read and any_read
were true on each table. Neither role had superuser, RLS bypass, effective
owner, whole-table INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER or REFERENCES
privileges. These effective permissions include inherited and PUBLIC grants
covered by the query. The two column grants in Query 6 are consistent with
full_insert being false. No metadata discrepancies were found.

All 14 focused offline history and configuration tests passed. Step 3B
is complete for metadata verification. Three of nine roadmap steps are
complete. Before final acceptance, test authenticated
two-user isolation and anonymous denial with real restricted sessions,
including cross-owner reads, spoofing and attempted fabrication of results.
Metadata review alone cannot establish runtime enforcement.

## Step 4 — Authentication implemented offline, live acceptance pending

Three of nine steps are complete. Step 4 remains open. No history writes,
migration changes or storage integration are included.

The dashboard uses the installed Supabase Auth SDK with the configured
HTTPS project URL and publishable key. Each operation gets its own client
with persistence and automatic refresh disabled. Registration always returns
to sign-in. Passwords leave the form for authentication only. The session
keeps a masked access token in server memory until logout, expiry or
invalidation. No refresh token is retained by GHOST.

The workspace checks Supabase get_user on entry and reruns. Protected
callbacks independently recheck identity because they can precede reruns.
Only a confirmed email account with authenticated role and audience,
explicit non-anonymous status and stable server-returned UUID qualifies.
This UUID owns dashboard objectives and identifies approval decisions.
No form field, decoded token or history record grants authority.

Expiry, changed identity or failed verification blocks access and requires
sign-in again. Logout clears local access even if remote sign-out fails.
The SDK logout endpoint uses the user's bearer token with local scope and
the publishable key. Each Streamlit session has separate state. Account
changes discard drafts, results, approvals and workflow references while
retaining session request counters (four Gemini and two Tavily maximum).
These limits are session-local. Logout cannot recall downloaded files or
guarantee immediate revocation of previously issued bearer tokens or media
URLs. Reruns require Auth connectivity. No continuous monitoring or automatic
cancellation of in-flight work is provided.

### Offline validation

39 focused authentication and download tests passed. The full suite passed
562 tests including 30 added cases. Dependency and diff checks passed.
Tests use synthetic HTTP responses through the installed SDK and Streamlit
AppTest. They exercise registration, sign-in, redaction, role and identity
checks, expiry, outages, session isolation, account switching, budget
retention and stale approval and download callbacks. Zero live Supabase,
Gemini or Tavily requests. Real authentication and database isolation remain
unverified.

### Mandatory live checks after separate approval

1. Confirm email provider, confirmation policy, safe redirect URL and free
   email allowance. Use two controlled mailboxes and isolated browser profiles
   A and B on localhost. Keep credentials and links out of reports.
2. Check signed-out denial, registration, confirmation, invalid passwords,
   successful login and refusal of anonymous or unconfirmed identities.
   Use only the built-in calculator for assignment checks. Confirm distinct
   server identities and independent results without Gemini or Tavily.
3. Log out A and switch accounts. Check drafts, results and stale callbacks
   are inaccessible, B remains signed in and expiry requires fresh login.
   Verify cross-account approval and download denial with controlled fixtures
   before final acceptance, including any previously issued media URLs.
4. With separate permission for database fixtures, use each user's restricted
   session to insert only execution_id and employee_id. Verify automatic
   ownership, own reads, empty cross-owner reads, anonymous denial and
   rejection of owner spoofing, changes, deletion and fabricated outcomes.
   Repeat both directions across all four tables with known existing child
   rows from a separately authorised trusted writer. Empty tables alone
   cannot prove isolation. Record only sanitised outcomes and arrange
   authorised fixture cleanup. This RLS exercise remains mandatory before
   Phase 6 acceptance.

### Step 4B — Live settings verified, two-account acceptance pending

One of one authorised read-only Auth settings requests returned HTTP 200
using the configured publishable key. Email is enabled, signup is allowed,
automatic email confirmation is off and anonymous sign-in is disabled.
This endpoint does not establish account availability, mail delivery,
redirect safety or user isolation. No sign-ins, account changes, database
operations, Gemini or Tavily requests occurred. The focused offline run
passed 68 tests across test_auth, test_app, test_downloads and
test_history_schema. Auth responses were mocked and SQL checks static.

Before continuing, the operator should inspect Authentication → Users for
two dedicated confirmed accounts, URL Configuration for the trusted Site URL
and email delivery settings for eligible recipients. Obtain separate approval
for any creation or configuration change. Prefer real dashboard registration
and email confirmation for missing accounts. Preconfirmed accounts alone
leave registration untested. Keep all credentials and links private.

Proposed next window after approval and account preparation: cap Auth at 24
requests including one wrong-password attempt, two independent sign-ins,
identity checks on reruns and calculator callbacks, logout, account switching
and natural expiry. Stop at the cap. Use distinct harmless drafts, check
the calculator only in A, then verify B stays separate and usable after A
logs out. Leave B idle until expiry and trigger a rerun. No external tools.
Account creation and confirmation need their own separately agreed allowance.

Step 3B metadata excludes client writes to the three result tables. Runtime
denial and positive owner controls still require separately authorised
fixtures and write tests. Empty reads cannot prove RLS. Step 4 remains open
and three of nine steps are complete.

### Step 4B — Dedicated account window, paused for local credential entry

The operator reports two distinct dedicated users, email enabled, anonymous
access and custom SMTP disabled, Site URL http://localhost:3000 and no
extra redirects. Confirmation and sign-in readiness remain unverified.
No signup or redirect is needed to test existing password logins.

68 focused offline tests passed again. A separate local Streamlit AppTest
with the configured sign-in gate and no submission exposed only Sign in and
Create account, no workspace session, objective input or downloads. This
does not establish live login or browser isolation.

A dedicated loopback test process on port 8526 uses in-memory HTTP hooks
to cap both sessions together at 24 Auth attempts (token, user and logout
only). At the manual handoff, zero of 24 consumed, zero Gemini or Tavily
calls and no database operations. Keep the same cap across continuations.
Check one incorrect password, then both accounts in separate browser
profiles. Stop on unexpected results. After login check distinct drafts,
A-only local calculator results, logout, account switching and natural
expiry on rerun. Do not submit an assignment. Known owner records and
write-denial tests remain deferred pending separate authorisation.
Step 4B is pending. Three of nine steps are complete.

### Step 4B — Manual results and remaining evidence

The operator reported nine live passes. The incorrect password was rejected,
A and B each signed in, and both dashboards appeared independently. A's
calculator ran successfully and B could not see its result. Signing out A
cleared A's workspace, B remained signed in, and switching accounts exposed
none of A's data. These observations establish workspace behaviour for the
tested sessions. They do not exercise email registration or database RLS.

23 focused offline tests passed for expiry, invalid identity and provider
responses, and static schema security. Local expiry blocks submission and
requires sign-in on rerun. Live natural expiry remains pending. After the
configured token lifetime, use Streamlit's Rerun in the same open tab and
check for the expiry notice and absence of private controls. A browser
reload or disconnected session alone cannot establish expiry.

No new provider calls in this review. The running test process returned no
request events on polling. Prior manual consumption and remaining capacity
within the original 24 Auth attempts are unknown. Do not reset the counter
or attempt additional live authentication without accounting for prior use.

Step 3B metadata confirms authenticated clients have direct INSERT only on
the two permitted assignment columns. No direct client writes are granted
on outcomes, verifications or artifacts. Runtime denial is still untested.
Before Step 5, a separately approved rollback-only SQL transaction can seed
one assignment and linked rows per owner, exercise restricted authenticated
roles with A and B claim contexts in both directions, verify own reads and
cross-owner absence, and require permission denial for otherwise valid
forged writes using savepoints. Roll back all fixtures. Controlled role
tests do not replace later real user-token checks through the data API.
Dashboard history integration requires Step 5. Step 4B remains open, 3/9
steps complete.

### Step 4B — Rollback probe prepared, manual result pending

Run the entire supabase/verification/phase6_isolation_rollback.sql file once
in the project's SQL Editor as postgres. Require an explicit PASS result
and successful final ROLLBACK. A blank result is inconclusive. The probe
looks up the two confirmed test users internally and uses fresh UUIDs.
It guards against custom triggers, rules, inheritance, identity/generated
columns and unexpected defaults before fixtures. The reviewed migration
contains no external calls or sequence allocation. Server audit or query
logs can remain. Run only against the reviewed schema without custom
side-effecting policies, functions or indexes. No existing rows are changed.

Client-role checks use local synthetic claims, positive owner controls,
both anonymous contexts and SQLSTATE 42501 for forbidden inserts. Static
file checks passed. No database execution or API calls by the assistant.
Real token/API isolation remains separate. Exact prior Auth usage remains
unavailable. Reserve zero further requests until reconciled. For expiry
use only a still-connected session past its known token lifetime and the
Streamlit menu Rerun. The local expiry guard runs before get_user. A new
session or generic sign-in screen is inconclusive. Step 4B remains open.

### Step 4B — Rollback isolation PASS, natural expiry pending

The operator ran the complete phase6_isolation_rollback.sql script once
in the GHOST Supabase SQL Editor and reported isolation_result = PASS.
The transaction ends with ROLLBACK. PostgreSQL enforced both owners'
visibility, cross-owner isolation, anonymous restrictions, owner assignment
and denial of spoofed ownership and fabricated outcomes, verifications and
artifact metadata. This was a real database test using synthetic claims.
It did not exercise the data API with signed user tokens. That check remains
required before Phase 6 acceptance. All nine manual live dashboard passes
stand.

Natural expiry remains unverified. In the same continuously connected tab,
wait until the last successful sign-in plus the confirmed access-token
lifetime and a safety margin. Choose Streamlit Rerun once. Record elapsed
time, the expiry notice and removal of private controls. Unknown timing,
a reconnect or a login form alone is inconclusive. No new calls or tests
were made during this update. Step 4B stays open (3/9 complete).

### Step 4 — Provisionally accepted for continued development

The operator deferred genuine natural expiry to Step 9. Step 4 is implemented
and provisionally accepted, with no claim of complete live verification.
Retain the 3,600-second natural expiry check and real user-token isolation
checks for final acceptance. Earlier manual and rollback results stand.

## Step 5 — Assignment persistence implemented offline, execution history blocked

On explicit Run assignment, the dashboard validates identity, objective,
employee, capabilities and budget before a single Data API insert. The
authenticated session uses the publishable key and user bearer token.
Only execution_id and employee_id are sent as row data. PostgreSQL supplies
owner_id. Dispatch requires HTTP 201 and exactly one returned row matching
the verified owner, submission UUID and selected employee. Calculator checks,
renders and approval continuations do not claim another assignment.

A conflict, denied request, timeout or unconfirmed response consumes the
submission locally and prevents planning. There is no automatic retry.
A lost acknowledgement may leave an assignment row without execution.
A row is never interpreted as an outcome, approval or instruction to run.
Using Run assignment against a real project will attempt a database write.
Live validation requires separate approval.

The current grants deliberately prohibit client writes to outcomes,
verification records and artifact metadata. Results remain session-local.
Stop here pending approval to design and prepare a restricted server-only
writer and any required migration. Preserve the atomic finalisation rules
above. No privileged connection, migration, history UI or storage work added.

Offline validation passed 11 new tests and 573 total tests. Dependency and
diff checks passed. All Data API responses were mocked. No live Supabase,
Gemini or Tavily requests. Steps 1–3 complete, Step 4 provisional, Step 5
partial, Steps 6–9 not started.

### Step 5B — Private history writer prepared offline

[Proposed migration](../supabase/migrations/20261217000100_history_finalizer.sql)
is unapplied. No login, server connection, dependency or secret was added.
DashboardSession accepts an optional server-injected HistoryWriter, disabled
by default. Only a confirmed assignment establishes the in-memory claim.
After a terminal run or approval continuation the writer rechecks the Auth
identity, execution and employee against the claim and workflow state.
It checks the summary, final invocation and evidence links, completed counts
and verified artifact bytes through read_verified. Blocked tasks can have
no invocation. Recovery contributes only the final check per task. Pending
approvals, previews and ordinary reruns do not write. No raw content,
credentials, paths, decisions or resumable state enter the payload.

The proposed ghost_finalizer role has NOLOGIN, NOINHERIT and NOBYPASSRLS.
It receives only private schema usage and function execution from this
migration. No client policy or table privilege changes. The SECURITY DEFINER
function runs with its trusted migration owner's authority, uses fixed SQL,
qualified relations and a pinned search path. Never expose ghost_private to
the Data API. Only a separately restricted backend may assume this role.
The verified subject comes from the server, and the function takes the
actual owner from the matching assignment. The database cannot prove tool
execution independently. Anyone holding writer authority could assert
results, so protect that boundary and never accept browser-supplied claims.

One transaction locks the execution for finalisation, inserts the outcome,
proofs and metadata and compares the stored projection with the supplied
canonical payload. Exact replays return already_recorded. Changed replays
or child failures abort. Unknown commit outcomes are unconfirmed. Preserve
the session result and never re-execute a tool to save history.

11 focused tests and 584 total offline tests passed. Dependency and tracked
diff checks passed. Tests used real local workflows and files, mocked Auth
and DB-API responses and static SQL checks. No PostgreSQL execution or live
provider requests. The SQL and deployment permissions remain unverified.

Before enabling, separately approve migration review and application,
verify function ownership and effective grants (including inherited grants),
client denial, wrong bindings, concurrent replay and rollback after child
failure. Provision only a restricted server identity and compatible TLS
transactional connection factory with commit on normal context exit and
rollback on exception. No PostgreSQL driver is currently configured. Verify
the hosting/free-tier connection path and test with controlled real accounts
and known records under separate approval. Step 5 remains partial. Step 4
is provisional with natural expiry deferred. Step 6 has not started.

### Step 5C — Offline review complete, application pending

Reviewed the existing writer and hardened the unapplied migration. A
transaction guard now rejects unexpected effective privileges, role
membership, direct history access or missing RLS before commit. No changes
to existing policies or the applied schema. The guard deliberately fails
closed if deployment-specific defaults conflict. A privileged administrator
can still exercise owner authority. The fixed SQL function runs as postgres
with pg_catalog first and pg_temp last, qualified tables, no dynamic SQL
and no client grants. Keep ghost_private outside exposed API schemas.
The database checks the assignment triple but trusts the server's verified
subject and execution evidence. Do not provision or share writer access yet.

33 focused offline tests passed. The last full suite was 584 passes in
Step 5B, before one additional static guard test. No live SQL execution.
From the project root copy each file separately, in order, into a fresh
GHOST SQL Editor query as postgres. Run each entire file once.

1. `pbcopy < supabase/migrations/20261217000100_history_finalizer.sql`
   Expect success without rows. This creates persistent database objects.
2. `pbcopy < supabase/verification/phase6_finalizer_readonly.sql`
   Expect one row with reviewed_function, writer_restricted,
   clients_excluded, no_extra_callers, rls_and_no_direct_writer_access and
   client_grants_preserved all true. The body checksum detects drift.
   This metadata query does not invoke the writer or insert records.

If migration fails, stop. If still in the failed transaction, issue
`ROLLBACK;` in that same session. In a fresh query run
`select to_regrole('ghost_finalizer'), to_regnamespace('ghost_private'), to_regprocedure('ghost_private.finalize_history(uuid,uuid,text,jsonb)');`
All null means the objects are absent. If any exist or the connection
dropped, reconcile the actual state before retrying. Never drop an existing
object or bypass the guard. A rollback cannot undo a committed migration.
On any verification mismatch keep the writer disconnected and report
only the check names or sanitised SQLSTATE for review.

Later controlled tests must verify actual role denial, cross-owner rejection,
child failure rollback, identical and conflicting replay, concurrent calls
and authenticated end-to-end persistence before activation. Step 5 remains
partial. No Step 6 work.

### Step 5D — Installed metadata confirmed, runtime probes pending

Operator-reported Step 5C live SQL Editor evidence: exactly one row,
reviewed_function, writer_restricted, clients_excluded, no_extra_callers,
rls_and_no_direct_writer_access and client_grants_preserved all true.
This confirms the reviewed metadata at that time. The writer stays disabled.

Open two SQL Editor sessions as postgres. Prepare the complete contents of
supabase/verification/phase6_writer_a_rollback.sql and
supabase/verification/phase6_writer_b_rollback.sql in separate tabs.
Run A once, then B about 3 seconds later while A is running. Both must
finish with ROLLBACK. Record only writer_a and writer_b or sanitised failure
stage and SQLSTATE. No output is inconclusive. Do not retry automatically
or grant role membership if SET ROLE fails.

A expects PASS. It checks the reviewed body, fixture safety, client denials,
direct outcome denial including the restricted role, owner and employee
mismatches, an artifact check failure after parent writes, no partial rows,
recorded, already_recorded and conflicting replay with original rows intact.
B expects PASS: competing call blocked. B checks a different backend holds
the matching advisory lock and tests a bounded competing call. Both scripts
use synthetic fixtures and database roles. They do not test signed API
tokens. Serialized editor tabs or a missed window may produce INCONCLUSIVE.
Uncommitted fixtures are invisible to B. Testing both callers' outcomes
after commit needs a separately approved shared fixture and cleanup plan.
No production writes or backend activation are authorised by these probes.

Provisioning plan only, after review and separate approval:
1. Confirm the free connection allowance, reachable endpoint and trusted CA.
   Use a dedicated backend login without administrative privileges, object
   ownership, RLS bypass or direct history grants. Require NOINHERIT and
   only permission to SET ROLE ghost_finalizer without delegation. Keep
   ghost_finalizer NOLOGIN and ghost_private outside exposed schemas.
2. Keep the login secret solely in server secret storage. No browser,
   public client, SQL history, source code, log or chat credentials. Verify
   TLS hostname and CA. Use a compatible PostgreSQL driver with a fresh
   transactional connection, autocommit off, bounded connect, lock and
   statement timeouts, rollback on error and close after transaction.
3. Check effective grants including PUBLIC and inherited access before and
   after SET LOCAL ROLE. The Step 5C no_extra_callers check intentionally
   rejects a new member. Review an exact backend-only allowlist before
   provisioning. Never add a client role. Test rollback, signed-in assignment
   binding and commit uncertainty before injecting HistoryWriter. The
   function trusts its caller to verify the subject and execution evidence.

13 focused offline writer tests passed, including static probe checks.
No live calls by the assistant. No new migration, credentials or driver.
Step 5 remains partial. Natural expiry remains deferred to Step 9.

### Step 5D — First runtime attempt blocked

Operator executed each script once. A returned FAIL role ghost_finalizer
42501. B returned INCONCLUSIVE: no overlapping session. A progressed
through the anon and authenticated denial checks but stopped before the
restricted writer call, lock and sleep. The original stage covered both
setting empty claims and SET LOCAL ROLE. The same claims setup had worked
for anon. Insufficient permission for session_user to assume the new role
is the leading explanation. Neither the precise statement nor a finalizer
defect is established by that stage label. B provides no concurrency verdict.

Run phase6_writer_role_readonly.sql alone first as postgres. It isolates
claims setup and actual role switching, checks session_user capability and
reports the writer's own schema and function privileges. A now preflights
the role before inserting anything. A and B identify role-switch failures
separately. Require PASS and true session_can_set, writer_usage and
writer_execute before using the revised pair. Otherwise stop and review
the result. Do not grant membership or run the function as postgres.
The six Step 5C metadata passes remain recorded. No grants, migrations,
writer activation or live reruns. Three focused static tests passed.
Step 5D remains open. Natural expiry stays deferred to Step 9.

### Step 5D — PostgreSQL 17 role blocker confirmed

Operator diagnostic: role_probe = FAIL SET LOCAL ROLE ghost_finalizer 42501,
pg_major = 17, same_session_role = true, session_can_set = false,
writer_usage = true, writer_execute = true. The editor cannot assume the
role. This confirms a harness permission failure before function execution.
The six Step 5C metadata passes stand.

Next run only phase6_writer_admin_readonly.sql as postgres. Expected flags
in order: true, true, false, false, true, true. Otherwise stop. PostgreSQL
17 can give a role creator ADMIN without SET or INHERIT. Confirm this
rather than assuming the hosted project permits self-granting.

Pending separate explicit approval only: from the project root generate
the complete opt-in A script with
`.venv/bin/python -B supabase/verification/prepare_writer_probe.py | pbcopy`.
Inspect and run the whole generated transaction once in SQL Editor as
postgres. Never extract or run the GRANT alone. It is ordinary transactional
DDL, not a session-local GRANT. The harness checks authority and adds only
SET for postgres, with INHERIT and ADMIN false on the new grant. A deliberate
caught exception rolls back the grant and fixtures before checking that
SET, inheritance and the fixture are absent. The outer transaction also
rolls back. No client membership or policy changes. If denied, stop.
Repeat the read-only authority check and Step 5C metadata check afterward.

The uncommitted grant is invisible to B. Do not run the original B with
this variant. During A's pause an optional second editor session can run
phase6_writer_lock_readonly.sql to check the same advisory key. LOCK HELD
only proves lock exclusion. Two actual restricted calls and committed
replay races remain deferred. Three directly relevant static tests passed.
No live changes, API calls or writer activation. Step 5D open, natural
expiry deferred to final acceptance.

### Step 5D — Administrative preflight confirmed, runtime pending

Operator-reported live read-only results: editor_ok=true, admin_only=true,
can_set=false, inherits_writer=false, writer_restricted=true,
clients_excluded=true. Controlled rollback testing is authorised. These
flags alone do not establish the original grantor or runtime success.

Run phase6_writer_restore_readonly.sql as postgres before and after the
probe. Require four true flags and the same non-null membership fingerprint
including grantor, row identity and all options. Stop on unexpected results.
The generator now requires exactly one original administrative membership
with a different grantor. The new transactional grant explicitly names
postgres as grantor and sets SET only. The script compares the original
row during the probe and after the nested rollback before the final
ROLLBACK. No separate grant or revoke is required. Recheck the six Step 5C
flags afterward. Use phase6_writer_lock_readonly.sql only for the optional
second-session lock check. No original B run. Two focused static tests
passed. No live changes or runtime results in this preparation step.
Step 5D remains open, including actual competing-writer verification.

### Step 5D — Restricted execution and rollback confirmed, concurrency open

Operator-reported live SQL results: original four checks PASS, Writer A
PASS, concurrent lock check INCONCLUSIVE, post-rollback four checks PASS,
identical membership fingerprint and all six Step 5C flags TRUE. Temporary
permissions were restored and the checked synthetic fixtures were absent.
A exercised the restricted role, denied direct writes and ordinary client
calls, rejected owner/employee mismatches, rolled back a late child failure,
and checked exact and conflicting replay. Do not repeat those checks.

The one-shot lock query needed a different backend holding the exact lock
at sampling time and a failed lock acquisition. Timing, serialization or
reuse of an editor backend could explain the result. No PID/timing evidence
selects a cause. This establishes neither a concurrency pass nor a defect.

Prepared scripts/check_writer_concurrency.py as a disabled, non-CLI helper.
It needs an approved dedicated test session and two fresh transaction-bound
connections. One fresh owner-scoped claim and an actual local calculator
result feed two restricted calls. Require distinct PIDs, observe the second
waiting on the first's exact advisory key, then commit A and require
already_recorded from B. No manual timing or repeated assignment. Two
offline coordination tests passed with simulated connections; no live
concurrency evidence. The probe requires persistent test records. A claim
or committed result may remain even after an inconclusive run. Inspect
before retrying and use a separately reviewed cleanup plan.

Next, confirm the free direct or shared session connection route and CA.
Review the exact backend-only membership allowlist before provisioning.
Use a dedicated NOINHERIT login, SET only on ghost_finalizer, no ADMIN or
client memberships, no direct history grants, no service key. Require a
reviewed PostgreSQL driver and verify-full TLS connection factory, bounded
timeouts, explicit transaction control and effective-grant checks. No driver
or login was provisioned here. Reconcile the previous Auth window or approve
a separate bounded test window. Combine the two-connection probe with
authenticated owner and cross-user reads of its known records. The calculator
does not supply artifact metadata. Verify that separately with an approved
known document fixture. Confirm the normal HistoryWriter path on a controlled
backend before dashboard enablement. Preserve the original client restrictions.
Step 5 stays partial. Natural expiry remains deferred to Step 9.

### Step 5E — Backend preparation and local acceptance

**Step 5 is open. Hosted provisioning, acceptance and activation are pending.**
The Step 5D hosted metadata and rollback results stand. No live project
calls, database changes, credentials or writer activation in this review.
Natural session expiry remains deferred to Step 9. Step 6 has not started.

- Proposed migration [20261217000200_history_backend.sql](../supabase/migrations/20261217000200_history_backend.sql)
  creates only ghost_history_backend with no usable password, two connections
  maximum and one SET-only membership in ghost_finalizer. No client, RLS,
  table or function changes. The new [seven-check query](../supabase/verification/phase6_backend_readonly.sql)
  retains the Step 5C protections and permits only this specific new member.
  The pre-provisioning no_extra_callers check must not be used after adding it.
- The server connection factory uses Psycopg 3.3.10, port 5432, verify-full,
  a local CA, project-specific usernames, bounded timeouts and a fresh
  transaction. It checks TLS, both database identities, all seven flags and
  role switching before returning the connection. No admin fallback.
  The existing dashboard calls the writer only after finalisation, including
  resumed work. Failures leave outputs available with unconfirmed history.
  Only an explicit server process opt-in can activate the dashboard writer.
- [Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres)
  document the custom role.project-ref shared Session pooler username.
  Use the shared IPv4 session endpoint or direct IPv6. No paid add-on or
  transaction pooler. [TLS instructions](https://supabase.com/docs/guides/platform/ssl-enforcement)
  cover the project root certificate. Client TLS terminates at the pooler
  when using it. Hosted routing, certificate validation and backend limits
  remain untested. Do not disable hostname checks for connectivity.

#### Evidence for this step

76 focused and 610 total offline pytest cases passed. Dependency and diff
checks passed. The driver installed on Python 3.12 macOS arm64. No cloud
deployment tested. The separate optional tests/pg17_history_offline.py
exercise used a disposable PostgreSQL 17.12 cluster on a private Unix
socket, TCP disabled. PostgreSQL roles, SQL migrations, RLS, locking,
writes, commit and cleanup were real. Authentication, HTTP and the Supabase
auth schema used offline fixtures. This did not test TLS or hosted tokens.

All seven checks passed locally as setup and restricted roles. Two distinct
backends contended on the exact execution lock. The first committed and the
second returned already_recorded. A changed post-commit payload raised the
expected History mismatch. A separate genuine Excel run used HistoryWriter.
Two owner-scoped reads matched their calculator/workbook outcomes, proofs
and artifact metadata with no foreign rows. The backend login could not
read the outcomes table directly. The test workbook and all four tables'
fixture rows were checked absent. Fresh bootstrap reproduced these results.
Both test servers stopped and temporary build/data directories were removed.

For local reproduction only, use a new owner-only directory under .venv
named pgtest.XXXXXX, PostgreSQL 17 initdb with bootstrap user, data directory
data, local trust inside this private socket directory only, host rejection
and UTF8. Start with listen_addresses empty, socket mode 0700, socket
directory the private directory and port 56437. With no PG environment
overrides, run `.venv/bin/python -B -m tests.pg17_history_offline "$directory" --bootstrap`.
Never point this fixture at a persistent or shared database.

#### Consolidated operator checklist — wait for separate approval

Safe preparation: confirm the Free project, two available database sessions,
Session pooler host on port 5432 in Connect, and the root certificate in
Database Settings → SSL Configuration. Use the trusted project dashboard.
Place the downloaded certificate at .secrets/supabase-ca.crt in the project.
Keep .secrets mode 700 and .env mode 600. Both are ignored. Check for psql
17 or newer with SSL support on the operator machine. No secrets in chat,
shell arguments, clipboard SQL, screenshots or tracked files.

1. **After approval for hosted provisioning and controlled testing**, run
   `pbcopy < supabase/migrations/20261217000200_history_backend.sql` from
   GHOST. Run the whole script once in the project's SQL Editor as postgres.
   Expect success. Then copy `pbcopy < supabase/verification/phase6_backend_readonly.sql`
   and run the whole SELECT separately. Expect one row with seven true flags.
   Stop on any discrepancy. Do not repeat the earlier migrations. Never
   compensate for an error by granting broader permissions.
2. **Password setup only after explicit credential approval.** The operator
   uses a separate administrative psql session for this one administrative
   operation. Never put administrative credentials in the application.
   Replace HOST and PROJECT_REF below with the non-password fields from
   Connect. Use the session pooler, not port 6543. Enter the operator database
   password only at the hidden local psql prompt. In psql use the protected
   [password command](https://www.postgresql.org/docs/17/app-psql.html)
   with a fresh password-manager secret for the backend role.

   ```sh
   PSQL_HISTORY=/dev/null psql -X -W "host=HOST port=5432 dbname=postgres user=postgres.PROJECT_REF sslmode=verify-full sslrootcert=$PWD/.secrets/supabase-ca.crt connect_timeout=8"
   ```

   ```text
   \password ghost_history_backend
   \q
   ```

   Use a private editor to store just GHOST_WRITER_HOST (hostname only)
   and GHOST_WRITER_PASSWORD (new restricted password) in ignored server
   .env or the backend secret manager. Never use a database URL, postgres
   password or service key for this login. Keep GHOST_HISTORY_ENABLED unset.
3. Run `.venv/bin/python -B -m scripts.check_history_acceptance preflight`
   for the read-only identity, TLS, role and permissions check. A failure
   blocks further work. Check host, certificate, pooler support and grants,
   never fall back to an administrator.
4. **Only with explicit test-record and cleanup approval**, run
   `.venv/bin/python -B -m scripts.check_history_acceptance accept` once in a
   private terminal. Confirm ACCEPT and enter dedicated A then B passwords
   only at hidden prompts. This is a new bounded window, independent of the
   earlier unaccounted authentication test. Expected success path uses 10
   Auth operations, two assignment inserts, eight Data API reads and up to
   two simultaneous restricted connections. No model or search calls.
   Expect claim, contention/replay, conflict rejection, workbook and both
   owners' comparisons to pass. The local workbook is removed. The ignored
   .secrets/phase6-acceptance.json reserves only two synthetic IDs. If
   interrupted or unconfirmed, never resubmit. Check for partial fixtures.
5. From the same checkout, generate
   `.venv/bin/python -B -m scripts.check_history_acceptance cleanup-sql | pbcopy`.
   Review the exact two UUIDs, test emails and employee predicate. This is
   a real, scoped deletion of approved test records in the SQL Editor.
   Never run the template directly or change its predicates. Require the
   final fixtures_absent result to be true. Keep the manifest until cleanup
   has been confirmed. Stop on any mismatch. No permanent cleanup grant.
6. **Separate activation decision after all evidence passes.** Keep the
   dashboard writer disabled until explicitly approved. Never use the
   acceptance script as a dashboard endpoint.

### Step 5E — Local certificate prepared, hosted provisioning paused

The operator confirmed Session pooler availability. Located psql 19.0 at
`/opt/homebrew/opt/libpq/bin/psql` (use the absolute path in the operator
command above). Copied only the certificate from Downloads/prod-ca-2021.crt
to .secrets/supabase-ca.crt. Verified the Supabase subject, CA constraint,
current validity, self-signature and loading into a local TLS trust store
with hostname checking. This does not verify the hosted endpoint. Directory
mode 0700, certificate and .env mode 0600, ignored and untracked.

GHOST_WRITER_HOST and GHOST_WRITER_PASSWORD are unset. Before provisioning,
record only the Session pooler hostname in GHOST_WRITER_HOST in the private
.env. Keep the password blank until the restricted login has been provisioned.
No role creation, hosted connection, acceptance run or activation performed.
Await explicit approval for the persistent migration, restricted password
setup, two-account acceptance and exact fixture cleanup as one window.
Activation remains a separate decision. No change to prior test evidence.

### Step 5E — Approved operator window, awaiting hidden credential entry

The operator approved backend provisioning, restricted credential creation,
hosted acceptance and cleanup of the two test assignments. Dashboard
activation remains separate and disabled. The configured pooler host passed
format checks and one live PostgreSQL SSLRequest handshake on 5432 negotiated
TLS 1.3 with the local CA and hostname verification. No login, SQL, Auth or
Data API operation was performed. The restricted password was still unset.

The approved Mac shortcut replaces separate SQL Editor and cleanup steps.
Use a private editor to set the ignored mode-600 .env GHOST_WRITER_PASSWORD
to a fresh 32–100 character password-manager secret using letters, digits,
underscore or hyphen. Never place the project administrator or test account
passwords in GHOST settings. Leave GHOST_HISTORY_ENABLED unset.

From the GHOST root in a private Mac Terminal run once:
`.venv/bin/python -B -m scripts.provision_history`. Only psql prompts
for the existing project database password. It applies the backend migration,
requires all seven checks and prompts twice for the new restricted password.
The application then uses the restricted identity for preflight. Enter
ACCEPT and the two hidden test account passwords in A, B order. If a new
fixture manifest was reserved, psql prompts again for the project database
password for scoped cleanup. Require explicit acceptance and cleanup success.
Do not repeat the migration after an error. Keep the manifest and report only
the last safe stage or SQLSTATE. Three new mocked operator tests passed.
No hosted migration, persistence result or cleanup is claimed yet.

### Step 5F — Live acceptance passed, Step 5 complete

Operator reported Step 5E acceptance exit 0 and cleanup across all four
tables. The restricted preflight passed TLS, identity and seven checks
again at activation. Graceful SIGINT stopped GHOST PID 61071. Its replacement
PID 8794 started 18 Dec 2026 at 22:58:09 local time with GHOST_HISTORY_ENABLED=1
only in its process environment. HTTP health returned 200. Listener inspection
confirmed only 127.0.0.1:8501. No credential or schema changes.

The operator reported this live result from `scripts.check_dashboard_history`
after activation using dedicated test account A:

> PASS: 31250 and 62500 verified; assignment, outcome and two checks read back.

The calculator verified both values. Authenticated retrieval matched the
persisted assignment, terminal outcome and two verification records. Raw
calculator outputs are not stored. The ordinary local preview remains
non-persistent. Step 5 is closed. The restricted writer remains enabled.
Step 4 remains provisionally accepted until natural expiry is tested in Step 9.

Rollback: verify the current listener PID and GHOST working directory before
sending SIGINT to that process. Restart from the project root using
`GHOST_HISTORY_ENABLED=0 .venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true --browser.gatherUsageStats=false`.
Confirm only the loopback listener and HTTP 200 at /_stcore/health.
This stops terminal history writes without deleting records or changing RLS.
For an approved enabled restart use the same command with the flag set to 1.

### Step 6 — Dashboard history and historical result retrieval (complete)

1. Reuse authenticated Data API access and RLS for a bounded, newest-first
   list and owner-checked lookup by execution ID.
2. Display stored employee, timestamps, outcome, counts, duration, verification
   statuses and artifact metadata. Distinguish missing outcomes from failures.
   Keep history read-only. Downloads from persistent storage belong to Step 7.
3. Test empty history, unavailable service, expired sessions, cross-user
   denial and reruns without execution, approval restoration or provider calls.


The authenticated dashboard now offers Assignment history → Load history.
The latest 20 submissions are ordered by creation time and execution ID,
newest first. Each explicit load uses the verified user's bearer token,
an owner filter and RLS. A nonempty page requires four bounded-scope
Data API reads. Empty pages need only the assignment query. All returned
owners, execution links, proof counts and artifact links are checked before
display. An incomplete or mismatched response clears the snapshot. Switching
the selection reuses the session snapshot. Refresh explicitly for newer work.
Existing authentication checks still apply on reruns. Logout clears history.

The view displays stored employee, execution ID, UTC times, terminal status,
counts, duration, verification records and file metadata. No recorded outcome
means execution is unconfirmed. Original objectives and raw outputs are not
stored. History cannot resume work, supply approval or grant a download.
The production writer and database configuration are unchanged.

80 focused offline tests passed (11 new history tests and 69 dashboard,
authentication, assignment and download regressions). HTTP was mocked in those tests.

The operator reported all seven manual live acceptance checks passed.
This closes Step 6. No separate per-check transcript was supplied.
Natural session expiry remains deferred to Step 9.

### Step 7 — Persistent artifact downloads (complete)

**7A — Capacity and configuration.** [Supabase Free](https://supabase.com/pricing)
capacity confirmed by the operator in Organization → Usage. Storage was
0/1 GB, egress 0/5 GB and cached egress 0/5 GB. This provides sufficient
headroom for the approved single Excel fixture and access checks. Pause near
limits. No paid fallback.

**7B — Hosted provisioning confirmed by operator.** The private
`ghost-artifacts` bucket has public access disabled and a 4,194,304-byte
limit (4 MiB). The migration succeeded including its exact MIME preflight.

- `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `application/vnd.openxmlformats-officedocument.wordprocessingml.document`
- `application/pdf`

Applied `supabase/migrations/20261218000100_private_artifacts.sql` once.
The operator reported only ghost_artifact_create (authenticated INSERT)
and ghost_artifact_read (authenticated SELECT) in the verification results.
Hosted read enforcement was verified after the correction below.
Policies require a non-anonymous JWT, exact
owner/execution/artifact UUID key and extension from a passed ghost_artifacts
row under RLS. [Operation restrictions](https://supabase.com/docs/guides/storage/security/permissions)
limit access to new uploads and authenticated reads. No list, signing, update,
delete, public access, elevated application key or writer permission changes.
Review any future permissive policies for overlap before applying them.

**7C — Private copies.** Disabled by default. The dashboard and transfer
boundary enforce 4 MiB for private storage. Larger local files keep their
original download and history metadata support. After a confirmed writer commit,
Save private copy explicitly uploads the selected locally verified file.
A session allows 20 transfer actions including up to two save attempts per file.
These bounds cannot measure organization-wide consumption. Every transfer
rechecks identity and committed metadata. Insert-only upload uses no upsert.
Readback reconciles lost responses and duplicates. A manual retry checks for
an existing copy first. No automatic workflow retries. Failed uploads leave
accurate generation metadata only. Existing local downloads remain independent.

History → Check & retrieve revalidates MIME, size and SHA-256 before sending
bytes through the authenticated Streamlit session. Save verified uses a
browser-local transient blob. No public, signed or reusable server download
URL. Previously delivered bytes cannot be revoked. No automatic backfill.
Storage RLS binds the object name to a verified record. It cannot attest to
the bytes supplied by a direct owner upload. GHOST rejects mismatched bytes,
and repairing a poisoned key requires separate reviewed operator action.

**7D — Evidence and pending acceptance.** 48 focused offline tests passed across
storage, dashboard history, downloads and writer tests. Real XLSX, DOCX and
PDF files with mocked HTTP, bounded retry, failure, owner mismatch, corruption,
logout, rerun and static SQL checks. Three targeted tests passed after the size change, including one new
boundary test and two dashboard regressions. The operator fixture was tested offline
with mock persistence. Natural expiry remains deferred to Step 9.

The first hosted save stopped during fixture write/readback. Operator SQL
confirmed one assignment, one outcome, two verifications, one artifact and one
Storage catalog entry for the reserved execution. The original error was suppressed.
Five focused offline diagnostic and integrity checks passed. The subsequent
hosted checks reused the same marker and workbook. Do not repeat save.

After successful controls, restart the local dashboard with the existing
writer enabled and the additional process flag, retaining localhost binding.

```sh
GHOST_HISTORY_ENABLED=1 GHOST_STORAGE_ENABLED=1 .venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true --server.fileWatcherType=none --browser.gatherUsageStats=false
```

Use separate A/B browser sessions. Retrieve A's test workbook from history,
save and reopen it, check the same values, confirm no reusable HTTP media URL,
and verify absence after logout or switching to B. Check refresh and isolation
without submitting any assignment. No Gemini or Tavily required.

**Rollback.** Restart with GHOST_STORAGE_ENABLED=0 and GHOST_HISTORY_ENABLED=1.
For hosted rollback, after review remove only ghost_artifact_create and
ghost_artifact_read from storage.objects in one transaction. Keep the bucket
private. Preserve history and all files. Use Storage APIs for separately
approved fixture cleanup only. Never delete storage catalog rows directly.

**Step 7 hosted read diagnosis — corrected.** The operator
confirmed all 23 diagnostic checks, including the administrative download hash.
All five failed authenticated GET events showed matching ownership and
`object.get_authenticated_info`. Supabase normalizes the optional `storage.`
prefix but retains the distinct `_info` suffix. The original exact download
predicate excludes this metadata operation. Logs establish this mismatch on
the hosted path, not a universal requirement for every Storage deployment.

**Hosted acceptance PASS — operator reported.** Two offline migration contract
tests passed. The operator applied `supabase/migrations/20261219000100_artifact_read_info.sql`
successfully (no rows returned). The SELECT predicate now also permits the
observed metadata GET under the same restrictions. Synthetic rollback-only RLS
returned PASS. Separately, live metadata and Storage GET both returned HTTP 200.
Owner readback, SHA-256, byte count, MIME, workbook amounts and formula expression
passed. Cross-user, anonymous and public reads were denied.

**Dashboard activation.** Restarted the local Streamlit process with
GHOST_HISTORY_ENABLED=1 and GHOST_STORAGE_ENABLED=1. Confirmed loopback-only
127.0.0.1:8501 and HTTP 200 (ok) on the health endpoint.

**Browser acceptance — 19 December 2026.** The operator reported all seven
checks passed using the existing Excel fixture. User A signed in, found the
assignment, retrieved the verified file, opened it and confirmed the amounts
and SUM formula. Refresh preserved retrieval without rerunning the assignment.
User B could not see A's assignment or download. Logout and account switching
cleared private controls. No public Supabase download URL appeared.
Step 7 is closed. Hosted browser evidence covers Excel. Word and PDF retain
offline coverage.

For a separately approved rollback restore just the original SELECT expression
using ALTER POLICY, keeping the bucket private and all records intact.

### Step 8 — Restart safety, duplicate prevention and recovery boundaries

**Complete.** The dashboard
publishes a random UUIDv4 request reference in the URL before submission.
It contains no objective, credentials, account ID or approval. A UUIDv5 based
on the verified owner's UUID and the reference identifies the execution.
The reference is untrusted and grants no access. Explicit logout removes it.

On a fresh authenticated session with a reference, the dashboard reads only
the matching owner and execution IDs under RLS, independently of the latest
20 history entries. Existing claims and ambiguous lookups block dispatch.
Malformed or repeated references also block dispatch. Even after a negative
lookup, the existing unique database key and exact confirmed INSERT remain
mandatory. Two tabs with the same reference cannot both claim it.

A claim without an outcome might represent running, interrupted or completed
work. Inspect history and affected outputs before deciding on separate work.
No automatic replay, approval restoration or re-execution to repair history.
An uncertain decision retires the active approval control. Existing writer
replay rules, storage checks, RLS and session-local provider caps are unchanged.

The guarantee is per owner and request while the claim exists. New assignment
rotates the reference. A clean URL or removed reference creates a separate
draft. Identical text alone cannot establish intent. Pre-Step-8 links lack a
reference. Neither live graph checkpoints nor session counters survive process
loss. History cannot authorize continuation or prove exactly-once external effects.

**Offline evidence.** 11 restart tests and 121 related regressions passed
(132 distinct tests). Mock HTTP and provider responses covered restored
sessions, racing claims, lost acknowledgements, interrupted execution, stale
approvals, account switching, lookup failures and explicit new work. No
hosted requests, migrations, provisioning or live provider usage.

**Manual acceptance passed — 19 December 2026.** The operator confirmed
restart safety, persistent history, rejection of invalid request references,
creation of a fresh request and zero session AI requests. Step 8 is closed.

**Reproduction only.** Leave the existing dashboard untouched. From the
project root, start a temporary localhost instance in a separate terminal.

```sh
GHOST_HISTORY_ENABLED=1 GHOST_STORAGE_ENABLED=1 .venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8502 --server.headless=true --server.fileWatcherType=none --browser.gatherUsageStats=false
```

1. Open http://127.0.0.1:8502 in a private window. Sign in, note the request
   reference, load history and note the newest execution ID. Run only the local
   calculator check. Expect 31250 and 62500. Do not press Run assignment.
2. After it finishes, stop only that terminal with Ctrl+C. Repeat the command,
   reload the same complete URL and sign back in. The reference should match.
   Expect no automatic calculator run, restored decision or new assignment.
   Check zero provider usage and unchanged history.
3. Open http://127.0.0.1:8502/?request=invalid in a separate private session.
   Sign in. Expect blocked submission. Click New assignment and check a new
   reference and blank draft with no execution. Sign out and stop port 8502.
   These browser checks use existing Auth and read-only history access.
   Actual claim collisions and lost acknowledgements were exercised offline.
   The regular port 8501 instance needs a planned restart to load these changes.

No new hosted changes required.

## Step 9 — Integrated acceptance and GitHub checkpoint, 19 December 2026

**Offline regression passed. Provisional acceptance approved for checkpointing.**
This section supersedes earlier progress notes. The one consolidated run
`.venv/bin/python -B -m pytest -q --tb=no --disable-warnings` passed 653 tests
in 28.91 seconds. Dependency compatibility and Git whitespace checks passed.
No additional live provider calls, hosted changes, migrations or fixture work.

### Evidence reviewed

- Authentication and sessions. The nine manual two-account checks passed.
  Incorrect passwords, logout and account switching were exercised live.
  Offline tests cover invalid identity, stale controls and simulated expiry.
- Persistence. Step 3 metadata review and Step 4B rollback tests confirmed
  constraints and role-based denials. Step 5E's successful operator run included
  restricted TLS access, contention, replay, conflict rejection and signed-in
  comparisons for both users. Cleanup was confirmed. Step 5F verified the
  activated writer and authenticated readback. Synthetic permission probes
  remain distinct from actual client write attempts.
- History, files and recovery. Steps 6–8 passed manual acceptance. Hosted
  Excel readback and denial controls passed. Word and PDF persistence coverage
  is offline. The existing Excel fixture and marker remain intact. Actual
  interruption and claim races at the dashboard layer used offline fixtures.

### Outstanding evidence and decision gates

1. Natural expiry is still unverified and required before public deployment. Use a freshly signed-in
   dedicated account in the current Step 8 build. Note sign-in time, load
   private history and keep the same tab, network and server connected for
   62 minutes. Prevent sleep. Do not refresh, restart or sign out. Choose
   Streamlit menu → Rerun once. Expect the expired-session notice, sign-in
   form and no private history, approvals or download controls. Record elapsed
   minutes and these observations only. A reconnect or blank sign-in screen
   is inconclusive. Auto-refresh is disabled. Expiry is enforced on interaction,
   not by a timer that erases an idle screen.
2. Earlier Step 4 mandatory live criteria lack separate evidence for signup
   and confirmation, unconfirmed-account denial, cross-account approval
   callbacks and previously issued local media access. The pre-created
   accounts and private Storage test do not cover all of these. Step 5E
   compared real owner reads, but its calculator owner had no artifact.
   Forged writes and anonymous database denials were tested with synthetic
   claims. Resolve these evidence gaps through existing records or an
   explicitly scoped acceptance decision before declaring full live coverage.
   No new accounts, write probes or live test window authorized here.
3. The operator authorized a checkpoint on main after staged content review.
   Keep environment files, certificates, private manifests and generated outputs
   excluded. Verify the pushed hash separately. This checkpoint does not
   authorize public deployment or Phase 7 implementation.
