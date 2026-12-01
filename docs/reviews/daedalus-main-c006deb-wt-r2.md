## Argus review

Rework-1 closes the four prior Criticals (rework gate reopen, plan-digest invalidation, Cursor `complete` wiring, scenario-3 journaled finish + CR-03…09), but scenario-3 finish still zeros `out_of_scope_count`, so G9 can miss out-of-scope writes after a crash. Domain pack `ticketboat` has no workflow-runtime invariants; not reviewed: `plugins/**` mirrors, bulk `cursor/**` duplicates beyond the PM/rule paths below, `docs/plans/daedalus-hardening-p2*`, most fixtures/`jsonschema-suite`.

**Done well:** `test_SM_rework_01_fail_rework_reopens_gates_for_admit_test` proves finish(fail) → `failed` → rework evidence invalidation → implement → `admit test`, matching the c006deb-1 failure mode.

**Since the last revision:** 4 earlier finding(s) verified fixed, 2 still open.

**1. [important · correctness] Scenario-3 reconcile finish hardcodes `out_of_scope_count: 0`, so G9 can miss scope breaches after crash recovery**
`_reconcile_finish_from_handoff` already has `changed` and the attempt’s `write_scope`, but always journals `out_of_scope_count: 0`. A normal `cmd_finish` computes `out_of_scope = changed − scope` and the reducer appends `out_of_scope_pending`. After crash-at-`after_handoff_write` with out-of-scope edits, resume completes the step without that pending entry, so `complete` can pass G9 when a clean finish would have forced `accept_scope`.
- Fix: Mirror `cmd_finish`: compute out-of-scope from `changed` vs `st["write_scope"]`, set the count on `finish_data`, and cover with a CR-recover-03 variant that edits outside scope then asserts `out_of_scope_pending`.
- Where: `.claude/scripts/lib/runtime.py:1445-1454`; `.claude/scripts/lib/runtime.py:768-769`; `.claude/scripts/lib/machine.py:519-525`
- Cost: Small local parity with finish; one recovery assertion
<!-- argus-finding:c006deb-7 -->

**2. [consider · correctness] `--idempotency-key` is accepted but never consulted**
`(still open from an earlier revision)` `cmd_admit` now looks up the key, but `cmd_init` still always creates a new run while only stamping the key on `run_initialized`. An admit idempotent hit after `_assert_lease` took a stale lease returns a new token without appending `lease_taken` or writing the manifest, so the returned lease is not on disk. Finish/other mutators still ignore the key.
- Fix: Lookup-before-create on `init`; on admit idempotent return, persist any taken lease (or assert lease after the hit); share one helper across mutators.
- Where: `.claude/scripts/lib/runtime.py:302-419`; `.claude/scripts/lib/runtime.py:532-544` (still open from an earlier revision)
- Cost: Small shared helper; closes AC-2 idempotency for real retries
<!-- argus-finding:c006deb-5 -->

**3. [consider · ownership] AC-13 timing and most SM-/U-/CR-* matrices remain deferred**
`(still open from an earlier revision)` No p95 timing harness for the 150 ms / fingerprint budgets. `SM-table-01` still samples edges; many plan U-/SM-/CR-* ids remain absent. `CR-recover-08` only asserts phase ∈ a broad set, not that policy drift reopened gate steps or invalidated evidence.
- Fix: Add the timing harness (fail only above 2×), expand table coverage, and tighten CR-08 assertions—or mark AC-13 / remaining matrices deferred in release notes.
- Where: `scripts/test-state.sh`; `scripts/test-recovery.sh:210-223`; plan AC-13/AC-6 (still open from an earlier revision)
- Cost: Test-only; no product behavior change
<!-- argus-finding:c006deb-6 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:c006deb20518188b72ffb02140d980ae8178c18e -->

<details><summary>Run notes</summary>

Config: domain ticketboat from /Users/fullscale/.workflow/config.yml; tickets.system linear from /Users/fullscale/.workflow/config.yml

Findings JSON: [daedalus-main-c006deb-wt-r2.json](daedalus-main-c006deb-wt-r2.json)

</details>
