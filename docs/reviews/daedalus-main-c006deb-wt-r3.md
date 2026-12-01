## Argus review

Rework-2 closes c006deb-7: scenario-3 reconcile finish journals `out_of_scope` like `cmd_finish`, and CR-recover-03 proves G9 with `E_COMPLETE_SCOPE_UNDECIDED`. Suggestions c006deb-5/6 remain. Domain pack `ticketboat` is missing (template only); focused paths only — not re-reviewed: `plugins/**` beyond the synced runtime mirrors, bulk `cursor/**`, p2 plans, fixtures.

**Done well:** `test_CR_recover_03_out_of_scope_pending_on_reconcile_finish` crashes after handoff with an out-of-scope write, then asserts `out_of_scope_pending`, journaled `out_of_scope_count`, and `complete` → `E_COMPLETE_SCOPE_UNDECIDED`.

**Since the last revision:** 1 earlier finding(s) verified fixed, 2 still open.

**1. [consider · correctness] `--idempotency-key` is accepted but never consulted**
`(still open from an earlier revision)` `cmd_admit` looks up the key, but `cmd_init` always creates a new run while only stamping the key on `run_initialized`. An admit idempotent hit after `_assert_lease` took a stale lease returns a new token without appending `lease_taken` or writing the manifest, so the returned lease is not on disk. Finish/other mutators still ignore the key.
- Fix: Lookup-before-create on `init`; on admit idempotent return, persist any taken lease (or assert lease after the hit); share one helper across mutators.
- Where: `.claude/scripts/lib/runtime.py:302-419`; `.claude/scripts/lib/runtime.py:532-544` (still open from an earlier revision)
- Cost: Small shared helper; closes AC-2 idempotency for real retries
<!-- argus-finding:c006deb-5 -->

**2. [consider · ownership] AC-13 timing and most SM-/U-/CR-* matrices remain deferred**
`(still open from an earlier revision)` No p95 timing harness for the 150 ms / fingerprint budgets. `SM-table-01` still samples edges; many plan U-/SM-/CR-* ids remain absent. `CR-recover-08` only asserts phase ∈ a broad set, not that policy drift reopened gate steps or invalidated evidence.
- Fix: Add the timing harness (fail only above 2×), expand table coverage, and tighten CR-08 assertions—or mark AC-13 / remaining matrices deferred in release notes.
- Where: `scripts/test-state.sh`; `scripts/test-recovery.sh:288-301`; plan AC-13/AC-6 (still open from an earlier revision)
- Cost: Test-only; no product behavior change
<!-- argus-finding:c006deb-6 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:c006deb20518188b72ffb02140d980ae8178c18e -->

<details><summary>Run notes</summary>

Config: domain ticketboat from /Users/fullscale/.workflow/config.yml; tickets.system linear from /Users/fullscale/.workflow/config.yml

Findings JSON: [daedalus-main-c006deb-wt-r3.json](daedalus-main-c006deb-wt-r3.json)

</details>
