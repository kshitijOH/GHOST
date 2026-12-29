# GHOST v1.2 availability monitoring

**The original workflow is published. The gateway correction awaits publication
and live verification.** The owner already applied the database migration
and configured the repository settings. Do not reapply the migration.
This is a readiness monitor. It does not sign in, submit assignments, generate
traffic to imitate users, wake sleeping apps or restore paused projects.

## What the probes establish

- Supabase receives a TLS GET to `/rest/v1/rpc/ghost_health_check` with a
  publishable key in the apikey header. Only HTTP 200, application/json and
  the exact scalar body `1` pass. This exercises the gateway, PostgREST and
  a constant database query. It does not test protected data, RLS, user
  sign-in, Storage, quotas or the history writer.
- Streamlit receives a separate unauthenticated HTTPS GET to
  `https://ghost-ai-employee.streamlit.app/_stcore/health`.
  The installed Streamlit 1.68.0 runtime returns HTTP 200, text/plain and
  exactly `ok` when ready for browser connections. Even a ready runtime can
  display a startup error from cloud.py. This is not an end-to-end app check.
- Neither check follows redirects. Supabase rejects every redirect. Only a
  Streamlit HTTP 303 with a single Location matching
  `https://share.streamlit.io/-/auth/app?redirect_uri=` followed by the
  exact health URL above (after one percent decoding) is recognised.
  Extra parameters, duplicate headers, alternate hosts and paths fail.
  The gateway receives no request, cookies or credentials. Its response
  does not establish whether GHOST is awake, asleep or requires sign-in.
- A bounded HTTP 200 HTML response with both
  “this app has gone to sleep” and “wake it” is a sleep indication.
  Unknown HTML, unexpected formats and oversized bodies cannot pass.
  Community Cloud can change the page or intercept the endpoint. Confirm
  ambiguous results manually. No automatic wake-up or browser simulation.

## Activation checklist (owner only, after approval)

1. Confirm current free-tier limits, allowed monitoring use and Actions
   allowance before activation. Use the standard public-repository Linux
   runner, no paid capacity or billing changes. Verify the pinned
   [checkout revision](https://github.com/actions/checkout/commit/08c6903cd8c0fde910a37f88322edcfb5dd907a8)
   against the upstream release before publication. The job uses the
   runner's Python 3.12 directly, with no dependency installation.
2. In the GHOST Supabase SQL Editor run this read-only preflight. Expect
   zero rows. If any overload exists, stop and inspect it. Do not replace it.

```sql
select p.oid::regprocedure as existing_signature
from pg_catalog.pg_proc p
where p.pronamespace = 'public'::regnamespace
  and p.proname = 'ghost_health_check';
```

3. Review and, only when authorised, run the entire
   [migration](../supabase/migrations/20261227000100_readonly_health_check.sql)
   once in the SQL Editor. It uses a transaction and plain CREATE FUNCTION.
   On failure, roll back any open transaction and investigate before retrying.
   Do not relax existing grants. The public schema must be exposed to the
   Data API and anon must already have schema usage. No schema or table
   grants are added. The function has no parameters and reads no tables.
   Assume anyone with a publishable key can invoke it, including outside CI.
4. Run these read-only checks. Expect one zero-argument integer SQL function,
   stable (`s`), invoker true, fixed search path pg_catalog then pg_temp,
   only SELECT 1 in its body, and no PUBLIC execute. The second query should
   return exactly one non-owner grant, anon EXECUTE without a grant option.
   The third should show execution only for anon among the six roles and
   schema usage for anon. Owner and superuser rights are inherent. Stop
   if results differ. The final scalar query is an editor smoke check only.

```sql
select p.oid::regprocedure, p.prorettype::regtype, l.lanname,
       p.provolatile, not p.prosecdef as invoker, p.proconfig, p.prosrc,
       not exists (
         select 1 from pg_catalog.aclexplode(
           coalesce(p.proacl, pg_catalog.acldefault('f',p.proowner))) a
         where a.grantee = 0 and a.privilege_type = 'EXECUTE'
       ) as no_public_execute
from pg_catalog.pg_proc p join pg_catalog.pg_language l on l.oid = p.prolang
where p.oid = 'public.ghost_health_check()'::regprocedure;

select a.grantee::regrole, a.privilege_type, a.is_grantable
from pg_catalog.pg_proc p cross join lateral pg_catalog.aclexplode(p.proacl) a
where p.oid = 'public.ghost_health_check()'::regprocedure
  and a.grantee <> p.proowner;

select rolname, has_schema_privilege(oid, 'public', 'USAGE') as schema_usage,
       has_function_privilege(oid, 'public.ghost_health_check()', 'EXECUTE') as can_execute
from pg_catalog.pg_roles
where rolname in ('anon','authenticated','authenticator','service_role',
                  'ghost_history_backend','ghost_finalizer')
order by rolname;

select public.ghost_health_check() as expected_one;
```

5. In **kshitijOH/GHOST → Settings → Secrets and variables → Actions** add
   these values privately. Copy only the two named settings from the
   approved project. Double-check the project hostname and key pairing.

| Type | Name | Value |
| --- | --- | --- |
| Repository secret | SUPABASE_URL | GHOST project HTTPS origin, one lowercase alphanumeric project label under supabase.co |
| Repository secret | SUPABASE_KEY | Existing publishable key starting with sb_publishable_ |
| Repository variable | STREAMLIT_APP_URL | https://ghost-ai-employee.streamlit.app |

   Never add account passwords, JWTs, secret keys, writer credentials or
   provider keys. Protect workflow edits and restrict repository write access.
   Secret values are not available to checkout. The monitor does not load .env.
6. After separate publication approval, merge the reviewed files onto
   default branch main. In **Actions → GHOST availability → Run workflow**,
   select main and run once after approval. Inspect both probe lines and the
   job summary. A green check alone cannot confirm runtime readiness.
   Confirm the next scheduled run separately. A skipped job
   is not a pass. No PR trigger is configured.
7. In GitHub personal **Settings → Notifications → Actions**, enable email
   or web notifications for workflow runs and select failures only if desired.
   Confirm subscription and delivery for the scheduled workflow actor.
   Check the Actions run list periodically. Missing runs may produce no alert.

## Operation and recovery

Scheduled at minute 17 every eight hours (00:17, 08:17, 16:17 UTC or
05:47, 13:47, 21:47 IST). Overlapping runs share a concurrency group.
The job limit is three minutes. Each service has a ten-second socket
timeout, an 8 KiB body limit plus one overflow byte, and at most one
retry after five seconds for connection errors, timeouts or 502/503/504.
The socket timeout is per blocking operation. The job deadline bounds
the whole run. Logs and the GitHub Actions job summary distinguish:

| Supabase | Streamlit | Verdict | Exit |
| --- | --- | --- | --- |
| ready | ready | Fully verified (both probes only) | 0 |
| ready | authentication_gateway_unconfirmed | Partially verified, explicit Actions warning | 0 |
| ready | sleeping, any other redirect or any other failure | Failed | 1 |
| any failure | any status, including gateway | Failed | 1 |

A gateway warning alone will not trigger failure-only notifications.
Check the hosted app manually if runtime confirmation is needed. A gateway
can mask an outage. No redirect is followed to obtain stronger evidence.
Logs use only fixed categories, service names, attempts, status codes, timings
and verdicts. Never enable verbose request tracing.

| Result | Owner action |
| --- | --- |
| authentication_gateway_unconfirmed | Review the warning and open the hosted app manually. Check Supabase separately if the job failed. |
| invalid_configuration, access_denied | Check repository values, project and RPC permissions. Do not substitute a privileged key. |
| http_404 | Check project status, migration, Data API schema cache and endpoint. |
| sleeping, redirect_rejected, readiness_unconfirmed, incomplete_unconfirmed, oversized_unconfirmed | Inspect the deployed app in a browser. Use the platform's manual wake control if appropriate. Do not follow redirects with credentials. |
| rate_limited | Wait for allowance recovery. Avoid repeated manual dispatches. |
| tls_failure, timeout, connection, protocol_failure, 5xx | Check provider status and certificate validity. Keep TLS verification enabled. Restore a paused project manually through Supabase if appropriate. |
| internal_failure, missing or failed job | Review the runner, Python version, workflow settings and sanitised status. Verify manually after correction. |

In public repositories GitHub may disable scheduled workflows after 60 days
without repository activity. Review the schedule monthly and use Actions →
GHOST availability → Enable workflow if disabled. Scheduled events can be
delayed or dropped. Free-tier services may still sleep or pause. Neither
uptime nor prevention of inactivity is guaranteed. Do not manufacture commits,
writes or visits to change activity signals.

To stop monitoring, disable this workflow in Actions and remove its dedicated
repository settings when unused. The RPC remains callable until separately
reviewed removal. Never drop an existing object without confirming ownership
and approval. Offline validation uses mocked HTTPS and static SQL/workflow
checks via `python -m pytest -q tests/test_availability.py`.
