## Scan mode

Use [scan-template.md](scan-template.md). Walk the entry points that the loaded stack packs list under **Entry points (scan mode)**. For unknown stacks, walk:
- HTTP routes, webhooks, queue consumers, scheduled jobs and CLI mains;
- IaC, CI and config files.

Apply these families:

| Family | Rule ids | Evidence bar |
|---|---|---|
| `secrets.*` | `committed_live`, `in_logs_or_bundle` | The value grants access. Account ids, emails and queue URLs are **not** secrets. |
| `infrastructure.*` | `iam_wildcard`, `secrets_in_environment`, `public_resource`† | Cite the policy and the resources it actually reaches. |
| `injection.*` | `sql`, `command`†, `template`† | Show the untrusted source → string-built sink path. A bound parameter is **not** injection. |
| `authz.*` | `idor`, `missing_server_check`†, `role_bypass`† | Show the endpoint and the missing server-side check. |
| `biz.*` | `unauthenticated_webhook`, `race_money`, `no_rate_limit`, `workflow_skip` | Show the reachable entry point and the business effect. |
| `supply.*` | `unpinned_dependency`†, `secrets_in_environment` | Cite the manifest or build step. |

† Not seen in the calibration scans; added to round out a family. Prefer an observed id.

Scan severity is `critical` or `high` only.
- **Exploitability:** `unauthenticated remote`, `authenticated low priv` or `authenticated high priv`.
- **Data at risk:** `business data` or `credentials`.

Dedupe by location and cause. Redact secrets to their first 4 characters plus the length.
