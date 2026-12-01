## Argus review

P1c delivers a coherent run store, hash-chained journal, table-driven machine and `/project-manager` wiring, but the rework loop after a failing gate step is broken, plan-digest drift does not reopen gates, Cursor packaging still teaches the 0.4.0 completion path, and crash-recovery coverage falls short of AC-6. Domain pack `ticketboat` (legacy `~/.claude/skills/argus/domains/`) has no workflow-runtime invariants; not reviewed: `plugins/**` mirrors, untracked `docs/plans/daedalus-hardening-p2*.md`, most generated `cursor/**` duplicates beyond the stale PM/rule paths named below.

**Done well:** Atomic `state.json` write (`temp` → `fsync` → `rename` → dir `fsync`/`F_FULLFSYNC`) plus journal-before-snapshot and exclusive `flock` in `lib/state.py` / `lib/journal.py` match AC-1/AC-2’s durability contract.

**1. [important · correctness] After test/review fail → rework, gate steps stay `done` so re-admit is refused**
`finish:test` with `verdict=fail` (and the same for review/QA fail paths) moves phase to `rework` while `step_finished` records the step as `done`. `rework_attached` only reopens implement layers; `g_admit_phase_step` allows only `pending`/`failed`. After rework → re-implement → `testing`, `admit test` raises `E_TRANSITION_INVALID`. `/project-manager`’s documented fail → rework → A2 loop cannot run. Confirmed in-test as a “product gap” in `scripts/test-state.sh`.
- Fix: On `rework_attached` (and/or when `plan_set_digest` changes), set `test`/`review`/`scan`/`qa` to `pending`, invalidate their evidence, and/or treat failing `finish` as `failed` not `done`. Add a regression covering finish(fail) → rework → implement → admit test.
- Where: `.claude/scripts/lib/machine.py:217-223`; `.claude/scripts/lib/machine.py:492-500`; `.claude/scripts/lib/machine.py:544-552`; `.claude/scripts/lib/runtime.py:1473-1516`
- Cost: Small reducer/runtime change; unblocks the Security: critical rework path
<!-- argus-finding:c006deb-1 -->

**2. [important · correctness] Plan-digest drift is journaled but does not invalidate or reopen gate evidence**
AC-7 requires a changed `plan_digest` to invalidate bound evidence and reopen test/review/QA. `_check_drift_for_admit` appends `drift_detected` and updates the per-plan entry, but never calls `_invalidate_gate_evidence`, never recomputes `manifest.plan_set_digest`, and never sets gate steps to `pending`. Stale claim evidence can still look fresh against an outdated `plan_set_digest` while plan content has moved.
- Fix: On plan digest change, recompute `plan_set_digest`, invalidate gate evidence (same helper as policy drift), reopen affected steps/phases, and cover with `U-drift-*`.
- Where: `.claude/scripts/lib/runtime.py:941-947`; `.claude/scripts/lib/runtime.py:987-999`
- Cost: Local admit-path fix; aligns drift with policy/commands handling
<!-- argus-finding:c006deb-2 -->

**3. [important · ownership] Cursor install trees still teach 0.4.0 “production ready” without `workflow.py complete`**
`.claude/commands/project-manager.md` and `.claude/rules/compounding-dev-cycle.md` require `complete` before production ready (AC-10/AC-14). Committed `.cursor/skills/project-manager/SKILL.md` and `.cursor/rules/workflow/compounding-dev-cycle.mdc` (and the `cursor/.cursor/` copies) still declare production ready from prose/gates alone and resume from the latest QA FAIL. `U-pm-wiring-01` only greps the Claude command file, so `--check`/CI can miss this. Cursor users of this hub skip the completion gate this release is meant to enforce.
- Fix: Regenerate with `scripts/build-cursor.sh` (or sync overrides) so Cursor PM/rules match 0.5.0; extend the wiring check to the Cursor skill/rule paths.
- Where: `.cursor/skills/project-manager/SKILL.md:74-76`; `.cursor/rules/workflow/compounding-dev-cycle.mdc:24-28`; `scripts/test-state.sh:394-400`
- Cost: Regenerated packaging + one assertion; no runtime change
<!-- argus-finding:c006deb-3 -->

**4. [important · reliability] Reconciliation scenarios 3–9 are incomplete or unproven; scenario 3 does not append `step_finished`**
AC-6 requires nine crash-injection outcomes. `scripts/test-recovery.sh` only exercises empty-change, admitted-never-started, torn line, and state-behind. Scenario 3 in `reconcile_locked` marks the step `done` and sets `handoff` only on the in-memory snapshot—no `step_finished`/`evidence_recorded`—so a later journal replay drops the handoff path and gates lose the report. Scenarios 7–9 are drift/compat side paths, not covered as resume crash cases.
- Fix: Append a proper `step_finished` (+ evidence) on scenario 3; journal handoff in the event payload; add CR-recover-03…09 kill tests as specified.
- Where: `.claude/scripts/lib/runtime.py:1295-1345`; `scripts/test-recovery.sh:60-97`
- Cost: Medium; needed before claiming crash-safe recovery on a Security: critical runtime
<!-- argus-finding:c006deb-4 -->

**5. [consider · correctness] `--idempotency-key` is accepted but never consulted**
`Journal.find_idempotency` exists, and CLI/init/admit accept `--idempotency-key`, but no mutating path looks up a prior key or returns the original result (AC-2). Retries can create duplicate work or duplicate runs on `init`.
- Fix: Before evaluate/append, if a key is present and found, return the stored result without writing.
- Where: `.claude/scripts/lib/journal.py:288-293`; `.claude/scripts/lib/runtime.py:499-603`
- Cost: Small shared helper on mutating commands
<!-- argus-finding:c006deb-5 -->

**6. [consider · ownership] AC-13 timing and most SM-/U-/CR-* matrices remain deferred**
No timing test reports p95 against the 150 ms / fingerprint budgets (AC-13). `SM-table-01` samples edges rather than every (state, event, tier) combination; many U-/SM-/CR-* ids from the plan are absent. Safe to ship only if called out as known deferrals with a follow-up plan—not as AC met.
- Fix: Add the timing harness (fail only above 2×) and expand table/recovery coverage, or explicitly mark AC-13/AC-6 partial in the release notes.
- Where: `scripts/test-state.sh:141-159`; `scripts/test-recovery.sh` (file); plan AC-13/AC-6
- Cost: Test-only; no product behavior change
<!-- argus-finding:c006deb-6 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:c006deb20518188b72ffb02140d980ae8178c18e -->

<details><summary>Run notes</summary>

Config: domain ticketboat from /Users/fullscale/.workflow/config.yml; tickets.system linear from /Users/fullscale/.workflow/config.yml

Findings JSON: [daedalus-main-c006deb-wt.json](daedalus-main-c006deb-wt.json)

</details>
