# Daedalus hardening P1c rework-2

- **Type:** Rework of [daedalus-hardening-p1c-rework-1.md](daedalus-hardening-p1c-rework-1.md) / [daedalus-hardening-p1c.md](daedalus-hardening-p1c.md)
- **Source review:** [docs/reviews/daedalus-main-c006deb-wt-r2.md](../reviews/daedalus-main-c006deb-wt-r2.md)
- **Security:** critical
- **Graph gate:** skipped
- **Profile:** root `.` · layer `lib` · packs `python`, `ci-cd`

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** critical
- **Security:** critical
- **Performance:** none
<!-- /daedalus:contract:workflow -->

## 1. Feature overview

Fix Argus finding c006deb-7: scenario-3 reconcile finish must record out-of-scope changes like a normal `finish`, so G9 cannot pass after crash recovery when out-of-scope writes exist.

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** `_reconcile_finish_from_handoff` computes `out_of_scope` from `changed` vs the attempt’s `write_scope` (same as `cmd_finish`), journals `out_of_scope_count`, and leaves `out_of_scope_pending` when non-empty so G9 refuses `complete` until `accept_scope`. A CR-recover-03 variant (or extension) edits outside scope before resume and asserts pending scope / `E_COMPLETE_SCOPE_UNDECIDED`. (Argus c006deb-7; parent AC-6 / G9)
<!-- /daedalus:contract:ac -->

## 3. Technical design

In `.claude/scripts/lib/runtime.py` `_reconcile_finish_from_handoff`, mirror `cmd_finish`’s out-of-scope computation (~768–769) into `finish_data` instead of hardcoding `0`. Ensure the machine reducer path that appends `out_of_scope_pending` runs. Add recovery test coverage.

## 4. Layer tasks

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **R1** Scenario-3 out_of_scope parity + CR test
  - files: `.claude/scripts/lib/runtime.py`, `scripts/test-recovery.sh`
  - ac: AC-1
<!-- /daedalus:contract:tasks -->

## 5. Integration and testing

CR path: admit implement → edit outside scope + write handoff → crash before finish → resume → `out_of_scope_pending` present → `complete` → `E_COMPLETE_SCOPE_UNDECIDED`.

## 6. File changes

<!-- daedalus:contract:files -->
**Modify**
- `.claude/scripts/lib/runtime.py`
- `scripts/test-recovery.sh`
<!-- /daedalus:contract:files -->

## 7. Dependencies / env

`DAEDALUS_CRASH_AT` as in parent.

## 8. Design reference

No visual change.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI-observable AC
<!-- /daedalus:contract:manual_qa -->

## 10. Next steps

Continue `/project-manager` Phase A on this plan.
