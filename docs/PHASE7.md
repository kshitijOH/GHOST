# Phase 7 proposal — Approval-gated Google integrations

Planning only. The project priorities identify Sheets and Gmail as future work.
No numbered Phase 7 scope was previously recorded. Confirm scope before implementation.

**Objective.** Let a signed-in owner export verified data to a selected spreadsheet
and prepare an email with a verified attachment. Require an explicit preview and
approval for every external write or send. Target ₹0 and stop if free access,
secure token handling or safe scopes cannot be established.

| Step | Work and acceptance target | Estimated effort | Operator action |
| --- | --- | --- | --- |
| 1 | Confirm free access, quotas, minimum permissions and test boundaries | 0.5–1 h | Approve scope and dedicated test account |
| 2 | Connect Google OAuth, separate owners, protect tokens and support revocation | 2–3 h | Configure test consent, client, redirect and server secrets privately |
| 3 | Bind approval to exact destination and content. Reject changes, stale decisions and replays | 1–2 h | Review previews and denial behaviour |
| 4 | Export a verified table to a test Sheet, prevent formula injection and verify readback | 2–3 h | Select a disposable sheet and approve one write |
| 5 | Preview recipient, subject, body and attachment digest. Require separate confirmation before sending | 2–3 h | Choose a controlled inbox and explicitly approve any test send |
| 6 | Test isolation, revocation, quotas, uncertain outcomes and restart safety. Document rollback and checkpoint | 1.5–2 h | Confirm results and approve Git actions separately |

Estimated 9–14 engineering hours, excluding provider review and operator wait time.
Reuse the existing registry, employee permissions, approvals, verified artifacts
and history. Never automatically repeat an uncertain write or send. Use offline
fixtures first. Keep scheduling and public deployment separate. Resolve outstanding
Phase 6 security coverage and verify natural expiry before public deployment.
