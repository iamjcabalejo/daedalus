# Daedalus hardening P1c rework-1

- **Type:** Rework of [daedalus-hardening-p1c.md](daedalus-hardening-p1c.md)
- **Source review:** [docs/reviews/daedalus-main-c006deb-wt.md](../reviews/daedalus-main-c006deb-wt.md)
- **Security:** critical
- **Graph gate:** skipped (no graph)
- **Profile:** root `.` · layer `lib` · packs `python`, `ci-cd`

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** critical
- **Security:** critical
- **Performance:** none
<!-- /daedalus:contract:workflow -->

## 1. Feature overview

Fix the four Critical (important) Argus findings from the P1c working-tree review so the rework loop, plan-digest drift, Cursor packaging, and reconciliation scenario 3 (+ CR coverage) match the parent plan's AC-6, AC-7, AC-10 and AC-14.

**Out of scope:** Suggestions c006deb-5 (idempotency lookup) and c006deb-6 (full SM/U matrix and AC-13 timing) unless cheap to land while fixing Criticals.

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** After `finish test|review|qa` with a failing verdict (phase → `rework`), attaching a rework plan and completing implement layers allows `admit test` again: gate steps (`test`, `review`, `scan`, `qa`) are `pending` (or the failing finish recorded `failed`), evidence for those gates is invalidated, and a regression covers finish(fail) → rework → implement → admit test. (Argus c006deb-1; parent AC-3/AC-10)
- **AC-2.** A changed `plan_digest` on admit/resume recomputes `plan_set_digest`, invalidates gate evidence, reopens affected gate steps/phases, and is covered by a `U-drift-*` test. (Argus c006deb-2; parent AC-7)
- **AC-3.** Cursor trees teach 0.5.0 completion: regenerate with `scripts/build-cursor.sh` so `.cursor/skills/project-manager/SKILL.md` and `.cursor/rules/workflow/compounding-dev-cycle.mdc` (and `cursor/.cursor/` copies) require `workflow.py complete`; extend `U-pm-wiring-01` to those paths; `scripts/build-cursor.sh --check` passes. (Argus c006deb-3; parent AC-10/AC-14)
- **AC-4.** Reconciliation scenario 3 appends `step_finished` (+ evidence as required) with the handoff in the event payload so journal replay retains the report; add crash-injection tests for CR-recover-03 at minimum, and land CR-recover-04…09 as far as existing `DAEDALUS_CRASH_AT` points allow (defer only with exact ids if a crash point is missing). (Argus c006deb-4; parent AC-6)
<!-- /daedalus:contract:ac -->

## 3. Technical design

1. **Rework reopen (AC-1):** In `machine.py` reducers / `runtime.py` `rework` path, on `rework_attached` set gate steps to `pending` and invalidate their evidence (same helper as policy drift). Optionally record failing finishes as `failed` instead of `done`. Keep implement-layer reopen from the rework plan.
2. **Plan digest drift (AC-2):** In `_check_drift_for_admit` (and resume drift), when a plan digest changes: update attached plan digests, recompute `manifest.plan_set_digest`, call `_invalidate_gate_evidence`, reopen test/review/qa (and layers whose tasks/AC changed when detectable).
3. **Cursor sync (AC-3):** Run `scripts/build-cursor.sh`; assert Cursor PM skill and compounding rule mention `workflow.py complete` / do not declare production ready without it.
4. **Scenario 3 (AC-4):** In `reconcile_locked`, when a validating handoff exists without `step_finished`, append the finish (+ evidence) under the lock like a normal finish path; add CR-recover-03…09 tests.

## 4. Layer tasks

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [x] **R1** Fix rework gate reopen / failing finish status
  - files: `.claude/scripts/lib/machine.py`, `.claude/scripts/lib/runtime.py`
  - ac: AC-1
- [x] **R2** Plan-digest drift invalidates and reopens gates
  - files: `.claude/scripts/lib/runtime.py`
  - ac: AC-2
- [x] **R3** Scenario 3 journaled finish + CR-recover tests
  - files: `.claude/scripts/lib/runtime.py`, `scripts/test-recovery.sh`, `scripts/fixtures/state/**`
  - ac: AC-4
- [x] **R4** Regenerate Cursor trees; extend U-pm-wiring-01; build-cursor --check
  - files: `.cursor/**`, `cursor/.cursor/**`, `scripts/test-state.sh`
  - ac: AC-3
- [x] **R5** Regenerated plugins if Claude sources changed; VERSION stays 0.5.0
  - files: `plugins/**`
  - ac: AC-3
<!-- /daedalus:contract:tasks -->

**Commands:** `bash scripts/test-all.sh`; `bash -n .claude/hooks/session-init.sh`; `scripts/build-cursor.sh` / `--check`; `scripts/build-plugin.sh --check` after Claude-side edits.

## 5. Integration and testing

- finish(fail) → rework → implement → admit test succeeds
- plan MD sync changing digest → admit refuses or reopens; stale gate evidence not fresh
- CR-recover-03: handoff on disk, kill before finish event → resume completes finish
- Cursor PM skill greps for complete / production-ready wiring

## 6. File changes

<!-- daedalus:contract:files -->
**Modify**
- `.claude/scripts/lib/machine.py`
- `.claude/scripts/lib/runtime.py`
- `scripts/test-state.sh`
- `scripts/test-recovery.sh`
- `.cursor/skills/project-manager/SKILL.md`
- `.cursor/rules/workflow/compounding-dev-cycle.mdc`
- `cursor/.cursor/**` (via build-cursor)
- `plugins/**` (via build-plugin if needed)

**Create**
- (none required beyond fixtures under `scripts/fixtures/state/` if CR tests need them)
<!-- /daedalus:contract:files -->

## 7. Dependencies / env

Same as parent: `DAEDALUS_CRASH_AT`, `DAEDALUS_NONINTERACTIVE`.

## 8. Design reference

No visual change.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI-observable AC; Operational QA remains parent AC-15
<!-- /daedalus:contract:manual_qa -->

## 10. Next steps

`/project-manager docs/plans/daedalus-hardening-p1c-rework-1.md` (orchestrator continues Phase A on this plan).
