# Argus token diet rework-2

- **Type:** Rework of [argus-token-diet.md](argus-token-diet.md)
- **Source review:** Suggestions from [tb-claude-custom-workflow-main-cac7e32-wt-r2.md](../reviews/tb-claude-custom-workflow-main-cac7e32-wt-r2.md); close `E_COMPLETE_AC_UNCOVERED` after splitting eval
- **Profile:** root `.` · layer `lib` · packs `python`, `ci-cd`

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** standard
- **Security:** none
- **Performance:** critical
<!-- /daedalus:contract:workflow -->

## 1. Feature overview

Land Suggestions cac7e32-2/3 and static tests for ship AC-6…8 so `workflow.py complete` can pass on the Code plan (bench gates live in [argus-token-diet-eval.md](argus-token-diet-eval.md)).

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** `unquote_git_path` correctly decodes git C-quoted UTF-8 octal escapes (latin-1 → UTF-8 round-trip). `prepare-08b` (or extend prepare-08) covers a path like `"a/caf\303\251.py"`. (Argus cac7e32-3; parent AC-4)
- **AC-2.** Parent AC-10 wording matches CI: dedicated `test-argus.sh` step **in addition to** aggregate `test-all.sh` (no false “never calls test-all”). (Argus cac7e32-2)
- **AC-3.** `scripts/test-argus.sh` gains `role-01`…`role-03` asserting role/`/argus` text for parent AC-6…8; all pass with `test-all --skip detector`.
<!-- /daedalus:contract:ac -->

## 3. Technical design

1. Fix `unquote_git_path` to `bytes(…).decode("unicode_escape").encode("latin-1").decode("utf-8")` (with fallback).
2. Add fixture/quoted path case in prepare tests.
3. Grep-assert role and command procedure strings.
4. Parent AC-10 already updated in the Code plan sync for this rework.

## 4. Layer tasks

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **R1** Fix `unquote_git_path` + prepare-08b fixture/test
  - files: `.claude/scripts/argus-prepare.py`, `scripts/test-argus.sh`, `scripts/fixtures/argus/prepare/`
  - ac: AC-1
- [ ] **R2** Add role-01…role-03 static procedure tests
  - files: `scripts/test-argus.sh`
  - ac: AC-3
- [ ] **R3** Regenerate plugin if prepare script changed; `build-plugin.sh --check`
  - files: `plugins/daedalus/`
  - ac: AC-1
<!-- /daedalus:contract:tasks -->

## 5. Integration and testing

`bash scripts/test-argus.sh` and `bash scripts/test-all.sh --skip detector` pass.

## 6. File changes

<!-- daedalus:contract:files -->
**Modify**
- `.claude/scripts/argus-prepare.py`
- `scripts/test-argus.sh`
- `scripts/fixtures/argus/prepare/` — UTF-8 quoted path fixture if needed
- `plugins/daedalus/` — via `build-plugin.sh`
<!-- /daedalus:contract:files -->

## 7. Dependencies / env

None.

## 8. Design reference

N/A

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI-observable AC
<!-- /daedalus:contract:manual_qa -->
