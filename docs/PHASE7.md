# Phase 7 — Approval-gated Google integrations

**Steps 1–5 complete. Step 6 local acceptance passed. Git checkpoint authorised.**
The 3–4 hour goal is a timebox. Prioritize secure local OAuth and the approval
boundary if setup or verification takes longer. No time target overrides a gate.

**Objective.** Let a signed-in owner export verified data to a selected spreadsheet
and prepare an email with a verified attachment. Require an explicit preview and
approval for every external write or send. Target ₹0 and stop if free access,
secure token handling or safe scopes cannot be established.

| Step | Work and acceptance target | Estimated effort | Operator action |
| --- | --- | --- | --- |
| 1 | Confirm free access, quotas, minimum permissions and test boundaries | 0.5–1 h | Review scope and test boundaries |
| 2 | Connect Google OAuth, separate owners, protect tokens and support revocation | 2–3 h | Configure test consent, client, redirect and server secrets privately |
| 3 | Bind approval to exact destination and content. Reject changes, stale decisions and replays | 1–2 h | Review previews and denial behaviour |
| 4 | Export a verified table to a test Sheet, prevent formula injection and verify readback | 2–3 h | Approve creation of a dedicated test spreadsheet |
| 5 | Preview recipient, subject, body and attachment digest. Require separate confirmation before sending | 2–3 h | Choose a controlled inbox and explicitly approve any test send |
| 6 | Test isolation, revocation, quotas, uncertain outcomes and restart safety. Document rollback and checkpoint | 1.5–2 h | Confirm results and approve Git actions separately |

Estimated 9–14 engineering hours, excluding provider review and operator wait time.
Reuse the existing registry, employee permissions, approvals, verified artifacts
and history. Never automatically repeat an uncertain write or send. Use offline
fixtures first. Keep scheduling and public deployment separate. Resolve outstanding
Phase 6 security coverage and verify natural expiry before public deployment.

## Step 1 — Architecture and offline contracts

### Cost, limits and consent

Google documentation checked 19 December 2026. These are published REST API
limits. The operator must confirm project limits, account eligibility and
remaining allowance before live actions. No MCP servers or paid tiers required.

| API | Published limits and controls |
| --- | --- |
| [Sheets](https://developers.google.com/workspace/sheets/api/limits) | No additional charge. Reads and writes each have 300 requests/min/project and 60/min/user/project. Google recommends payloads around 2 MB or less. Local previews cap the serialized table request at 500,000 bytes. |
| [Gmail](https://developers.google.com/workspace/gmail/api/reference/quota) | Use only the no-cost Standard Tier. Published limits are 1,200,000 quota units/min/project and 6,000/min/user/project. Each messages.send consumes 100 units. Never enroll in Scaled Tier, attach billing or increase quotas. |
| [Account sending limits](https://support.google.com/mail/answer/22839) | Separate anti-abuse and mailbox limits apply. Personal Gmail may block above 500 emails/day or 500 recipients per message. Workspace account limits differ. Acceptance permits only one approved send to one controlled recipient. |

[External / Testing](https://support.google.com/cloud/answer/15549945?hl=en)
allows up to 100 listed testers. Expect a warning and seven-day authorization
expiry for these feature scopes, including any offline refresh token. Individual
access tokens expire sooner. Workspace administrators can deny consent.
Personal mode only authorizes the creator, so choose External / Testing for
multiple identities. Stop on blocked consent. Before wider release, review
[Google verification requirements](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification)
including scope justification, branding, privacy policy and demonstration
requirements. Testing authorization is insufficient for public rollout.

### Step 2 handoff — operator setup only

1. Use a dedicated unbilled Google Cloud project, e.g. GHOST Workspace Test.
   Keep it separate from the Gemini project. Confirm Standard Tier. In APIs &
   Services → Library enable only Google Sheets API and Gmail API. Check Quotas
   & System Limits. Stop if billing, a paid plan or broader permissions are required.
2. In [Google Auth Platform](https://developers.google.com/workspace/guides/configure-oauth-consent)
   → Branding → Get started, enter GHOST, a monitored support address and
   developer contact. Choose External and leave publishing status at Testing.
   Under Audience → Test users add a dedicated Google test account, and a
   second controlled account for later isolation testing. Use real Google
   accounts, independent of the Supabase example test identities.
3. Under Data Access declare `openid`, `https://www.googleapis.com/auth/userinfo.email`
   (requested as `email`), `https://www.googleapis.com/auth/drive.file` and
   `https://www.googleapis.com/auth/gmail.send`. If a scope is absent from the
   picker, use the manual scope field. Stop if the console demands a broader
   scope. Declaring scopes does not grant the app access.
4. Under [Clients](https://developers.google.com/workspace/guides/create-credentials)
   → Create client → Web application, name it GHOST Local. Add exactly
   `http://127.0.0.1:8765/oauth2/callback` as an authorized redirect URI. No
   trailing slash, wildcard, JavaScript origin or Supabase redirect. The
   local listener is separate from Streamlit on port 8501.
5. Save the client ID and secret privately in the ignored local `.env` as
   `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`. Keep downloaded
   JSON outside Git. Never paste credentials into chat or shell commands.
   Setup was reported complete. See the Step 2 checks below before consent.

### Trust boundaries for Steps 2–3

- Supabase Auth remains the sole GHOST identity. Bind Google access to a
  freshly verified owner, the same active Streamlit login and a new server
  connection UUID. The provider account is identified by verified issuer
  and subject. Show verified email for preview, never use email as ownership.
- Use a server-side [authorization code flow](https://developers.google.com/identity/protocols/oauth2/web-server)
  in a separate browser tab, PKCE S256, a single-use high-entropy state and
  OIDC nonce bound to the initiating owner/session and requested feature.
  Bind only to loopback, enforce the exact callback path and host, expire
  pending grants after five minutes, suppress request logs and redirect to
  a clean URL. Never put tokens or the OAuth code in Streamlit query parameters.
  Validate [ID tokens](https://developers.google.com/identity/openid-connect/openid-connect)
  including signature, issuer, audience, expiry, nonce, sub and verified email.
  Recheck GHOST login before accepting the result. Reject mismatched accounts,
  absent grants, replay and account switching. Local loopback is for this Mac
  only. A future hosted callback requires a separately reviewed HTTPS endpoint.
- Request identity plus one feature scope on demand. [drive.file](https://developers.google.com/workspace/sheets/api/scopes)
  grants access to specific app-created or explicitly authorized files. It
  permits more operations than GHOST exposes. Initially use GHOST-created
  test spreadsheets only. An arbitrary pasted ID cannot grant access.
  [gmail.send](https://developers.google.com/workspace/gmail/api/auth/scopes)
  is sensitive. No mailbox reading, draft management, full Drive scope or
  domain-wide delegation. Reconcile the scopes actually returned by Google.
- Use online access only. Keep the access token masked in server memory for
  that login only. No persistent refresh tokens, global credential cache,
  agent state, history, browser storage or logs. Reconnect after expiry or
  restart. Invalidate pending actions and erase local grants on sign-out,
  revocation, account changes or loss of identity. On explicit Disconnect,
  explain that [Google revocation](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)
  can remove all scopes for this user across the project. Confirm, revoke
  server-side and clear local access even if remote revocation fails. Report
  unconfirmed revocation and direct the user to Google Account → Security →
  third-party connections. Logout alone does not revoke Google's grant.

### Action contracts and dispatch gates

`ghost/integrations/google_actions.py` contains frozen validated inputs,
a credential-free connection snapshot and a versioned SHA-256 preview digest.
Use only trusted server snapshots. A digest detects changes and can never
authorize an operation. Nothing is registered or executable in Step 1.

1. Later expose a capability only when the connection, employee policy and
   grants permit it. Proposed roles are Data Analyst and Executive Assistant
   for Sheets, Executive Assistant for Gmail. Require `external_write` and
   `requires_approval=True`. Preserve the dashboard's blanket external-write
   refusal until an exact per-action gate is ready. Keep private destinations,
   content and bytes out of planner prompts, logs and persistent history.
2. Resolve private details from the owner and trusted sources before preview.
   Reuse ToolRegistry.prepare_review, executor approval interrupts and
   DashboardSession. Show the Google account, exact destination, all content
   and consequences. Bind owner, account, connection, execution, task, tool,
   invocation, input reference and frozen arguments. Recheck all of them and
   the digest just before dispatch. Require a fresh preview for any change.
   Approval expires after five minutes or on disconnect. Never restore it.
3. For mail show the complete To list, subject, exact plain-text body and
   attachment UUID-derived filename, format, size and SHA-256. No CC, BCC,
   arbitrary headers, custom From or hidden recipients. Use one verified
   FileInfo and authenticated storage.transfer readback if attaching. Recheck
   owner, bytes and hash before sending the same immutable payload. Refuse
   missing, modified or unapproved attachments. Never hydrate a file from
   a model-supplied path. The initial live test uses one recipient.
4. For Sheets display new file title or authorized spreadsheet ID and resolved
   title, new tab, A1 extent and every typed cell. No overwrites or append.
   Use [spreadsheets.create](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets/create)
   with initial grid data or an [atomic batch](https://developers.google.com/workspace/sheets/api/guides/batch)
   adding a tab and its cells together. Encode text with stringValue, even
   when it starts with '='. Never use formulaValue or USER_ENTERED. Verify
   returned spreadsheet and tab IDs, then read back exact dimensions, types
   and values. Missing or conflicting evidence is unverified.
5. Call [messages.send](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send)
   only with userId=me, a validated MIME envelope and a consumed approval.
   Require a successful response with message ID for API acceptance.
   [Delivery is separate](https://developers.google.com/workspace/gmail/api/guides/handle-errors).
   Verify receipt and attachment hash in the controlled inbox manually.
6. Reuse the durable owner/execution claim, one-shot registry challenge,
   approval decision and restricted finalizer. Consume before network I/O.
   Only a live, owner-matched interrupt may resume. Never replay after a
   crash, failed history write or lost acknowledgement. History remains
   metadata-only. Do not claim exactly-once provider effects. Reject duplicate
   proposals in a plan and require a distinct human decision per action.
7. Add separate RequestBudget counters for Google calls at the transport
   boundary, including failed attempts. Initial live cap per owner/test window
   is one Sheets write, two Sheets reads and one Gmail send. Reserve readback
   capacity first. Use a single coordinated tester before multi-user quota
   control is available. Enforce timeouts, disable automatic SDK retries and
   redirects, and preserve Gemini/Tavily limits. For 401/403 stop and review
   grants, for quota errors stop, and for uncertain writes including timeout
   or 5xx mark the result unconfirmed and reconcile manually. Never resubmit
   a write to verify it. RecoveryPolicy already blocks automatic external
   retries. Suppress provider bodies and sensitive headers in errors.

### Evidence

26 focused offline tests passed with real registry challenges, synthetic
inputs and test-only mock handlers. Covered ownership, expired or missing
grants, digest changes, attachment checks, malformed input, consumed challenges,
disabled tools and timeout recovery. Phase 6's 653 tests are prior checkpoint
evidence. No live Google, Gemini, Tavily or Supabase requests, new dependencies,
credentials, hosted changes or billing actions. OAuth, callback handling, live
writes, provider verification and dashboard controls remain future work.

## Step 2 — Google OAuth connection, complete

The operator reported an External/Testing web client, a controlled test user,
four consent scopes and the Sheets and Gmail APIs enabled. The two optional
local settings passed presence and format checks. Only live consent can
establish that Google accepts these credentials and the callback registration.
The installed google-auth library is now an explicit dependency.

- `ghost/integrations/google_callback.py` handles one active connection flow
  per Mac. Only an explicit Connect click opens 127.0.0.1:8765. An opaque
  single-use start link sets a short-lived HttpOnly SameSite=Lax callback
  cookie, then redirects to Google with state, nonce and PKCE S256. The listener
  checks the host, route, state and cookie, rejects duplicate parameters and
  replay, and redirects to a clean completion page. No access logging. Only the
  initiating dashboard can consume the result. Cancel, finish, sign-out or a
  five-minute timeout closes the listener. Never share a start link.
- `ghost/integrations/google_oauth.py` checks the Supabase login before
  initiation and before and after code exchange. The server exchanges once
  with the fixed redirect, client secret and verifier. The Google library
  validates signature, issuer, audience and token lifetime with Google keys.
  GHOST checks nonce, authorized party, verified email, subject, access-token
  hash when supplied and exact scopes. Adding a capability requests the union
  of this login's active scopes and the new capability, under the same Google
  subject. A failed upgrade cannot replace the prior grant.
- `ghost/google_views.py` exposes the local dashboard controls after login.
  The display reflects the last verified grant. No background polling or
  automatic refresh. Masked access tokens remain in the individual dashboard
  session. On interaction, expiry at the earlier of the reported lifetime and
  one hour clears local Google access. Expired GHOST authentication, sign-out,
  session loss and restart also require a fresh connection. No credentials
  enter assignment state, persistent history, logs or the database.
- Disconnect requires confirmation for the current connection UUID. It clears
  local state even if Google revocation fails. An unconfirmed revocation must
  be checked under Google Account → Security → Third-party connections.
  The [revocation endpoint](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)
  can revoke other grants for the same Google user and Cloud project. Sign-out
  only clears local access. No executable Google tools or approval changes.

### Offline evidence

25 OAuth tests passed, including locally signed test JWTs, signature tampering,
wrong identity, replay, PKCE, cookie and state checks, session separation,
expiry, consent upgrade, failure and revocation. 110 related configuration,
authentication, dashboard, history, restart and action-contract tests passed.
A local HTTP listener check using synthetic callback data verified loopback
binding, Host rejection, cookie, state, clean redirect, single consumption
and shutdown. No external redirects followed. Dependency checks passed.
No live Google, Supabase, Gemini or Tavily API calls during these checks.

### Completed manual live acceptance on this Mac (reproduction only)

Use a separate terminal in the project root. Keep the regular dashboard and
its writer settings untouched. Use a private browser window, allow ordinary
first-party cookies and keep port 8765 free. This test uses real Supabase
authentication and Google OAuth, with no business actions or model calls.

```sh
GHOST_HISTORY_ENABLED=1 GHOST_STORAGE_ENABLED=1 .venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8502 --server.headless=true --server.fileWatcherType=none --browser.gatherUsageStats=false
```

1. Open http://127.0.0.1:8502 and sign into GHOST as A. Expand Google account.
   Choose Connect Sheets → Continue to Google. Use only the listed Google
   tester. Verify the app and requested permissions, then approve if expected.
   Stop for unexpected scopes, blocked consent or billing prompts.
2. After the completion page, return to the original dashboard tab and click
   Finish connection within five minutes. Confirm the correct account, Sheets
   access and expiry. Streamlit Rerun should keep the connection without a new
   consent flow. A hard reload can end this session.
3. Choose Connect Gmail and repeat with the same tester. Expect Sheets and
   Gmail. Do not submit an assignment. Check an isolated browser signed into
   GHOST as B shows no linked Google account. Do not grant B access.
4. In A, check the project-wide warning. Only if this dedicated project's
   grants may be revoked, tick confirmation and click Disconnect Google.
   Expect local disconnection and Google acceptance. Stop on unconfirmed
   revocation. Check removal in Google Account after propagation.
5. Sign out, then stop only the temporary dashboard with Ctrl+C. Report pass
   or failure stages and safe error categories only. Never share a consent
   URL, code, cookie, email, token, client credentials or screenshots of them.

**Operator-reported live acceptance PASS.** All nine checks passed, including
Sheets consent, access retained across a Streamlit rerun, combined Gmail and
Sheets permissions, isolation from User B during A's connection and Google's
acceptance of revocation. No spreadsheet changes or email sends occurred.

Cancelled, expired and unconfirmed attempts failed closed. Fresh requests
worked. The listener accepts one launch and one callback per five-minute
request. Finish connection checks for a completed callback. If still waiting,
finish consent in the original tab. For a cancelled, expired or failed flow,
cancel any remaining prompt and use a fresh Connect link. An old link cannot
be reused. The transient friction did not establish a defect. No OAuth code
or security settings were changed for Step 3.

## Step 3 — Action-specific approval and replay protection

A confirmed owner/execution insert creates an in-memory GoogleReviews instance
for this dashboard login. A historical row cannot construct a live decision.
The employee registry, active plan, exact task, owner, connection, scope,
external-write classification and typed registry challenge must agree. Unknown
writes remain disabled. Real Google handlers and employee permissions are
absent. No connection, historical approval or digest can grant permission alone.

- The preview shows the Google account and escaped values. Email includes
  every To recipient, subject, plain text and any verified attachment filename,
  size and SHA-256. Sheets includes the resolved title, ID or explicit new file,
  tab, A1 range and every typed cell. An existing destination requires a trusted
  title resolver. No resolver means no approval. Private attachments use the
  owner's loaded history and verified Storage transfer, subject to session caps.
- An opaque ticket identifies the exact pending preview. Rerenders cannot
  renew it. The five-minute ceiling starts at challenge creation. Grant expiry
  and the existing 120-second default executor deadline may end it earlier.
  Reject and Cancel both deny and consume the request. Cancellation has its
  own dashboard notice. Invalidated decisions cannot be restored.
- The registry consumes the original challenge and compares resolved inputs.
  Immediately before an approved dispatch, the reviewer consumes the ticket
  under a lock, rechecks the owner, connection and context, resolves any
  attachment again and compares the entire snapshot. A changed proposal
  needs new review. A task or identical serialized action already previewed in
  this execution cannot receive another ticket. This is exact duplicate
  protection, not semantic matching across independently approved assignments.
- Session locks, the durable assignment claim and one-use graph resume guard
  protect concurrent clicks and restarts. No automatic retry for an external
  write. Unverified effects prompt a destination check. A new assignment
  requires new approval and cannot prove a prior provider effect did not occur.

**Evidence.** 134 focused offline tests passed, including 22 new tests for
action previews, typed input binding, fresh artifact checks, ownership, stale
or concurrent clicks, expiration, rejection, cancellation, timeouts and replay.
The end-to-end offline cases exercised real Streamlit AppTest controls, LangGraph
interrupt/resume, registry review and executor recovery with test-only Google
permissions, mocked planning, private argument resolution, Storage and handlers.
A handler returning successfully is not evidence of a real provider effect.

**Manual acceptance boundary.** No live business operation is required or
available here. Optional local check on a freshly loaded dashboard: confirm
the employee capability lists omit both Google writes and OAuth controls
remain separate. Do not submit an assignment or repeat consent. In Steps 4–5,
wire trusted argument resolution and the same verified attachment bytes to
the adapters, verify provider receipts independently, and test reject/cancel
before any separately approved live action. Step 4 supersedes this earlier test boundary for Sheets only.

## Step 4 — Google Sheets

The session registry offers sheets_export to Data Analyst and Executive Assistant
with an active drive.file grant. The local export form supplies a validated
one-task plan through the normal durable assignment claim, LangGraph interrupt
and single-use review. Its table bypasses the AI planner. Use only non-sensitive
data. The general objective field still goes to Gemini.
The plan accepts rows as a compact JSON string (4,000 characters maximum).

Creation writes typed cells including literal formula-like strings. Only files
created and verified on this connection qualify for a new tab. An existing
destination gets a fresh title and collision check before atomic batchUpdate.
There is no overwrite, append, arbitrary file lookup or sharing operation.
[Sheets GET](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets/get)
checks the file ID, title, tab ID, tab name, extent and each userEnteredValue.
Only matching readback earns a receipt. This verifies transfer, not the factual
accuracy of supplied numbers. The latest approved range can be read explicitly
if read budget remains. Reconnecting clears eligibility for earlier files.

Each dashboard session admits one export attempt per minute and at most one
per execution. Each attempt allows one POST and two GETs including failures.
No automatic retries. This local guard cannot coordinate separate servers or
browser sessions. Use one tester and one write total for initial acceptance.
If interrupted or uncertain, inspect Google Drive directly and stop. A file
may already exist. Never resubmit to check.

**Offline evidence** — 137 focused tests passed across Sheets, action contracts,
approval, OAuth, employee policy and registry. Mocked HTTP covered creation,
fresh tabs, changed titles, typed readback, formula rejection, isolation,
timeouts, quotas, replay and dashboard controls. No live business writes.

### Step 4 controlled procedure (completed)

1. Use the localhost launch command in Step 2 on port 8502 with the updated
   code. Sign in and connect Sheets only with the controlled test account.
2. Expand Google Sheets export. Leave New spreadsheet, GHOST TEST DATA,
   Amounts and the sample rows unchanged. Click Review Sheets export.
   Avoid Run assignment. Reject and confirm no file appeared.
3. Click New assignment and review again. Check account, destination, tab,
   A1:B3, headers Example and Amount, Test A 12500 and Test B 18750.
   Only if correct, click Approve once. Stop on any unexpected result.
4. Expect verified completion. Click Read exported cells once, compare all
   six cells and use Open verified spreadsheet to inspect the single file.
   Rerender without resubmitting. Confirm no duplicate, zero Gemini/Tavily
   calls and no second write. Do not run a second export in this test.

**Step 4 closed.** The operator confirmed live that rejection created no
spreadsheet, approval created exactly one GHOST TEST DATA spreadsheet, and
readback returned 12500 and 18750. No additional live Sheets check was run.

## Step 5 — Gmail

Only the Executive Assistant can use gmail_send with a verified gmail.send
connection. The local Gmail message form supplies a one-task plan through
the existing durable claim and approval interrupt without invoking AI.
The preview binds the connected account, recipients, subject, plain text
and optional private file. Choose only a verified PDF, DOCX or XLSX from
the signed-in owner's loaded history. Private Storage must contain the file.
Preview and approval each consume a private read. Approval rechecks the
hash and binds those exact bytes to the one-use send permit.

The adapter encodes [MIME as base64url](https://developers.google.com/workspace/gmail/api/guides/sending),
checks the serialized headers, and posts to users/me/messages/send once.
A successful HTTP response and valid message ID establish Gmail acceptance
only. An ambiguous outcome consumes the session attempt. Never resend on
timeout or missing ID. Check Sent and the controlled inbox manually. One
attempt per dashboard login is a local limit. Separate new assignments
after login are distinct claims. No provider-wide deduplication is assumed.

**Offline evidence** — 109 tests passed across Gmail, approvals, action
contracts, employee permissions, OAuth and Sheets. Eight new mocked cases
covered dashboard send, three attachment types, timeout, quota, missing ID
and invalid ID. No live sends, Gemini or Tavily requests during implementation.

### Step 5 controlled procedure (completed)

1. Restart the local test dashboard using the Step 2 command. Sign in and
   connect Gmail with the controlled Google account. Load assignment history.
2. Use Gmail message only. Enter one inbox you control, a test subject and
   non-sensitive plain text. Select the existing private test XLSX if available.
   Click Review email and reject. Confirm no message in Sent.
3. Choose New assignment. Repeat the form. Verify the account, recipient,
   subject, body and file name, byte count and SHA-256. Record the hash
   locally. Approve once only if everything matches. Stop on uncertainty.
4. Confirm the Gmail acceptance notice. Rerender and check Sent for exactly
   one message. Check actual receipt separately. Download the attachment
   and compare its SHA-256 using shasum -a 256 on the downloaded path.
   If no eligible file exists, record attachment acceptance as pending.

**Step 5 closed — operator-reported live PASS.** Gmail returned a message ID.
The controlled recipient confirmed delivery and the approved subject and body.
The received XLSX opened and its data matched the original workbook. Sent
showed one GHOST test message with no visible duplicates. A separate recipient
SHA-256 comparison was not reported. Delivery evidence applies only to this
test. The application verifies API acceptance only.

## Step 6 — Integrated safeguards and checkpoint preparation

**Local acceptance PASS.** 168 focused offline tests passed, including 12 new
Gmail and Sheets restart cases. Reproduce from the project root with

```sh
.venv/bin/python -B -m pytest -q tests/test_google_*.py tests/test_restart_safety.py tests/test_employees.py tests/test_registry.py
```

- Fresh dashboard logins using the same request reference retained the claim,
  restored no grants or approvals and refused stale decisions and resubmission.
  Pending review and confirmed disconnect produced zero business calls.
  Timeout, HTTP 401, 403 and 503 produced one attempted write, no automatic
  retry and no verified result. Provider error details stayed private.
- Existing coverage passed for cross-owner and changed-account rejection,
  attachment integrity, revocation failure, HTTP 429, budget limits,
  concurrent decisions, uncertain responses and readback mismatches.
- These tests use mocked Google and Supabase services. Live evidence comes
  from Steps 2, 4 and 5. No new live writes, revocations or forced faults.
  No multi-server quota guarantee or provider exactly-once guarantee.
  Keep testing local and coordinated. Phase 6 natural expiry remains a
  pre-deployment requirement.

### Rollback and reconciliation

1. Stop submissions. For any uncertain action check Sent, the controlled
   inbox or the destination spreadsheet manually. Never resend or rewrite
   to check status. Retain the assignment claim.
2. If removing access, have the owner confirm the project-wide impact before
   using Disconnect Google. If revocation is unconfirmed, remove access in
   Google Account third-party connections. Sign out and stop the local app.
3. Omit GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET from the
   runtime configuration including .env, then restart in a fresh session.
   Check that Google consent is unavailable and both actions absent from
   the catalogue. Preserve Supabase history, writer and private Storage.
   Disabling integration cannot retract email or undo spreadsheet changes.

### Remaining limitations and checkpoint

Local OAuth testing requires an approved test account and a fresh connection
after session loss. Live evidence covers one new spreadsheet and one email
with XLSX. Additional tabs, PDF and DOCX sending, error injection and Google
restart scenarios have offline coverage only. No inbox monitoring, guaranteed
delivery, global quota enforcement or provider-wide exactly-once guarantee.
The deferred natural session expiry check remains required before public
deployment.

The owner authorised the Phase 7 checkpoint on main. The 168 focused tests
above are the latest evidence. No deployment authorised.
