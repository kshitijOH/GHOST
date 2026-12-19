# GHOST v1.0 — invite-only launch

Use a public sign-in page with a private, allowlisted workspace. The Cloud
entry point is **cloud.py**. Keep **app.py** for local development. No Google
OAuth client, offline token, Gmail or Sheets action is needed in the cloud.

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
This confirms permission metadata. Hosted runtime quota enforcement remains
unverified.

**Hosted startup pending** — The operator confirmed Python 3.12.16 and
dependency installation. The initial deployment stopped at the raw XSRF
flag check. The effective-protection change passed 22 focused offline tests,
including in-memory rejection of tokenless requests. Hosted acceptance
requires the approved code update and the final `[auth]` section above.
After the hosted reboot, confirm the invite-only sign-in page loads without
a startup warning. If blocked, inspect only the sanitised startup labels.

## Phase 8 — Daily usage visibility

The operator confirmed hosted Gemini usage of 4/4 for the user and 4/12
for the project. The session counter showed only 1/4. The fourth daily
reservation was for planning. Generated-text display still awaits a live
check after reset. Authentication, history, private retrieval, user isolation
and corrected routing passed operator checks.

Before publishing the dashboard change, apply only the additive migration
below once in the GHOST Supabase SQL Editor as postgres after approval.

```sh
pbcopy < supabase/migrations/20261220000200_hosted_quota_snapshot.sql
```

Expect success without rows. The private stable function is restricted to
the existing backend via ghost_finalizer. It returns UTC day, the verified
owner's two totals and the two project totals. No other owner records or
identifiers are returned. Aggregate changes can still reveal activity in
a small project. No counter, reservation function or existing grant changes.

After the approved push, sign in with each invited account separately.
Check Session usage and Hosted daily usage, remaining amounts, and next
reset at 00:00 UTC (05:30 IST). Refresh daily usage and confirm no change
to session counters. Compare with the operator's known counters for the
same UTC day. Do not submit work to test exhaustion. Preflight checks
current limits before planning and the atomic reservation remains mandatory
at dispatch. No allowance is inferred when the snapshot is unavailable.
A missing migration blocks hosted planning. Roll back the dashboard code
first if needed. Never reset counters to test.

Offline validation passed 106 focused tests with simulated providers and
database responses. Live SQL and dashboard verification remain pending.
