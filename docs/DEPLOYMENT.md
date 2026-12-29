# GHOST v1.0 — invite-only launch

Use a public sign-in page with a private, allowlisted workspace. The Cloud
entry point is **cloud.py**. Keep **app.py** for local development. No Google
OAuth client, offline token, Gmail or Sheets action is needed in the cloud.

See [availability monitoring](MAINTENANCE.md) for the separate, approval-gated readiness workflow, permission checks and recovery steps.

## Release gates

1. [Natural expiry](PHASE6.md#natural-session-expiry--pass) passed live on
   the local dashboard. The operator signed in at 4:07 PM IST on 19 December
   2026 and used Streamlit Rerun after the required 62 minutes. The expiry
   notice and sign-in form appeared. Private history, downloads and approval
   controls disappeared. This release gate is closed.
2. Confirm enough free capacity, no paid fallback, pay-as-you-go disabled,
   and both configured Gemini models eligible for free use. Keep the test
   group small. Check the Supabase plan, database, Storage, egress and Auth
   rate limits. Stop on insufficient capacity or unclear billing.
3. Get explicit approval for hosted settings, migration, Git checkpoint and
   deployment. Keep the app private during the smoke test if available.
   Review the remaining Phase 6 evidence gaps before making the URL public.

## Supabase setup — completed for GHOST

The steps below are for reproduction on a new project only. Do not reapply
the migration to GHOST.

- Use the existing project. Under Authentication → Users, copy the UUID of
  each confirmed invited account for the allowlist. Never use an email or
  user-editable profile field as identity. Keep anonymous sign-ins disabled.
- Under Authentication → Sign In / Providers → User Signups, turn off
  **Allow new users to sign up** and save. Keep email login enabled.
  This project-wide change also affects new local registrations. The hosted
  form and server independently block registration. The UUID allowlist
  restricts GHOST access. Existing Supabase users retain their own RLS rights.
- From the repository root on the Mac, copy the new migration only.

```sh
pbcopy < supabase/migrations/20261220000100_hosted_provider_limits.sql
```

In the project's SQL Editor open a fresh query, paste, review and run once
as postgres. Expect success without result rows. On error stop, roll back
any open transaction and inspect before retrying. Do not rerun Phase 6 SQL.
In a fresh query paste and run the following file's contents.

```sh
pbcopy < supabase/verification/hosted_limits_readonly.sql
```

Require one row with all five checks true. This verifies metadata only.
The migration adds a private RLS table and one fixed-search-path routine.
Only the restricted backend acting as ghost_finalizer can reserve quota.
The routine requires a matching open assignment for the verified owner.
No client gets direct access. No history grants or Storage policies change.

| Hosted requests | Login limit | Owner / UTC day | Project / UTC day |
| --- | ---: | ---: | ---: |
| Gemini, primary and fallback combined | 4 | 4 | 12 |
| Tavily basic | 2 | 2 | 6 |

These are conservative application limits, independent of provider quotas.
A reservation commits before each outbound attempt, including retries.
The global and owner increments succeed together or roll back together.
An uncertain commit blocks transmission and may spend a slot. No refunds.
UTC dates roll over independently of login. Daily counters hold UUIDs,
dates, providers and counts, never prompts or keys. They remain in the
private table pending a retention policy. Local tools and other uses of
the same keys are outside these hosted counters. Monitor actual usage.

## Streamlit Community Cloud

1. After the approved checkpoint is on GitHub, open [Community Cloud](https://share.streamlit.io/).
   Choose Create app → deploy from GitHub. Select **kshitijOH/GHOST**,
   branch **main**, file **cloud.py**. In Advanced settings select **Python
   3.12**. The root requirements.txt pins direct packages to the tested versions.
2. In Advanced settings → Secrets, enter the following top-level TOML with
   placeholders replaced privately. Keep the flags quoted. Use the existing
   **restricted** Session pooler credentials. Never use an admin password,
   service-role key, OAuth client or a value supplied in chat. Do not paste
   the entire .env. For the CA use the contents of .secrets/supabase-ca.crt
   including the BEGIN and END lines. The app validates a single PEM CA,
   writes a temporary owner-only file for libpq and removes it after connect.
   TLS certificate and hostname checks remain mandatory.

```toml
GHOST_HOSTED = "1"
GHOST_ALLOWED_USER_IDS = "<confirmed-user-uuid>,<second-confirmed-user-uuid>"
GHOST_HISTORY_ENABLED = "1"
GHOST_STORAGE_ENABLED = "1"
SUPABASE_URL = "https://<project-ref>.supabase.co"
SUPABASE_KEY = "<publishable-key>"
GHOST_WRITER_HOST = "<existing-session-pooler-hostname>"
GHOST_WRITER_PASSWORD = "<restricted-ghost_history_backend-password>"
GHOST_SUPABASE_CA_PEM = """
<complete project CA certificate PEM>
"""
GEMINI_API_KEY = "<free-tier-key>"
GEMINI_MODEL = "<existing-primary>"
GEMINI_FALLBACK_MODEL = "<existing-approved-free-fallback>"
TAVILY_API_KEY = "<free-tier-key>"

[auth]
cookie_secret = "<generate a fresh 64-character lowercase hex secret>"
```

Keep `[auth]` last, below every root-level setting. Generate the section
once on macOS with the following clipboard-only command. Replace the
example section with the clipboard contents. Never duplicate the section
or reuse a Supabase password. Save and reboot the hosted app.

```sh
.venv/bin/python -c 'import secrets; print("[auth]"); print("cookie_secret =", chr(34) + secrets.token_hex(32) + chr(34))' | pbcopy
```

[Community Cloud overrides](https://docs.streamlit.io/deploy/streamlit-community-cloud/status)
the raw XSRF flag. Streamlit 1.68.0 also enables XSRF through the
[auth section](https://docs.streamlit.io/develop/api-reference/configuration/config.toml).
GHOST checks the effective server predicate and requires the cookie secret
when relying on that path. Supabase remains the identity provider.
CORS must be enabled independently. Recheck the internal server predicates
before upgrading Streamlit. Missing or unknown protections block startup.

3. Use one UUID without a comma if only one owner is approved. Leave out the
   fallback line if unconfirmed. The hosted entry refuses missing mandatory
   settings, unsafe static serving, disabled XSRF/CORS protection or Google
   OAuth client credentials. Hidden error details protect browser output.
   Never expose logs or use a public source branch open to unreviewed edits.
4. Deploy only after approval. Confirm Linux dependency installation and app
   startup. Keep credentials in [Cloud Secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management).
   Do not commit secrets, CA files, logs or outputs.

## Hosted acceptance and rollback

- In separate private browser profiles check signed-out access, denial for a
  non-allowlisted test account, correct invited login, no registration or
  Google controls, isolation between invited users and sign-out clearance.
- Use **Run local engine check** once. Expect 31250 and 62500 with zero AI
  calls. This check does not exercise hosted persistence. Load existing
  history, retrieve an owned private file and check the other account cannot.
- With separate live usage approval only, submit one small calculator and
  Excel objective. Verify approval boundaries, private download, history
  readback after login and no replay on refresh. Check actual usage against
  the reserved counts in SQL Editor without exposing account data.

```sql
select provider, attempts from ghost_private.provider_usage
where bucket = 'project' and utc_day = (now() at time zone 'UTC')::date;
```

- Use **Prepare private** then **Save verified**. Current files are ephemeral.
  Only an explicit verified private save persists an eligible file up to
  4 MiB. Hosted delivery uses an authenticated session and browser-local
  blob URLs. No reusable Streamlit media route is issued by the app.
- On failure, stop traffic by restricting access or taking the Cloud app
  offline. Remove hosted credentials if compromised and rotate affected keys.
  Do not revert to hosting app.py, disable TLS/RLS, clear quota records,
  duplicate assignments or rerun an uncertain submission. Leave the private
  migration in place pending review. Preserve the known working local build.

## Evidence

222 focused offline tests passed on Python 3.12, including 12 hosted tests.
Local pip check passed. Tests used simulated identities and provider transports,
mocked database calls and static SQL checks.

**Operator-confirmed Supabase acceptance** — Public registration was disabled
and saved. The hosted provider quota migration ran successfully. The read-only
verification returned true for all five checks (`restricted_function`,
`private_table`, `restricted_callers`, `clients_excluded`, `no_direct_access`).
Hosted startup subsequently passed with Python 3.12.16 and the effective
XSRF protection check.

## Phase 8 — Deployed MVP

**Closed with deferred acceptance.** [GHOST v1.0](https://ghost-ai-employee.streamlit.app)
is deployed on Streamlit Community Cloud with an invite-only workspace.

| Operator-reported hosted acceptance | Result |
| --- | --- |
| Authentication, execution engine and persistence | Passed |
| Private artifact retrieval and user isolation | Passed |
| Corrected automatic routing and research prohibition | Passed |
| Daily quota enforcement, dashboard, refresh and account-specific usage | Passed |
| Generated-text display | **Deferred — Gemini daily user quota exhausted** |

The operator applied the quota snapshot migration and confirmed the hosted
dashboard after checkpoint `552307d`. The earlier 106 focused quota tests
used simulated providers and database responses. The private lookup returns
the verified owner's counts and aggregate project usage. Preflight checks
supplement atomic reservations. Refresh consumes no AI requests.

During the generated-text attempt, planning used the fourth daily Gemini
reservation. Usage reached 4/4 for the user and 4/12 for the project despite
only 1/4 in that session. Execution stopped before text generation.

**Remaining check.** After the normal 00:00 UTC (05:30 IST) reset and
separate approval, run one general-knowledge assignment prohibiting web
research. Confirm zero Tavily requests and that any semantically inconclusive
text displays “Generated — factual accuracy unverified” while the verdict
stays inconclusive and dependent tasks remain blocked. Offline coverage
does not establish this hosted result.
