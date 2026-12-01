# Argus token diet — evaluation (Phase 6)

- **Type:** Follow-up to [argus-token-diet.md](argus-token-diet.md) (Code T1–T12 + rework-1 shipped separately)
- **Complexity:** Operator / paid bench
- **Ticket:** none
- **Depends on:** committed hub with T1–T12; maintainer `--total-budget-usd` and product-repo PR pick

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** standard
- **Security:** none
- **Performance:** critical
<!-- /daedalus:contract:workflow -->

## 1. Feature overview

Prove the token-diet recall and token gates on the bench and one real PR. The Code plan lands the plumbing; this plan is the ship gate for comparative claims (parent roadmap bar).

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** Quality gate (bench). On `bench/review/` (19 defect + 6 clean) at **k = 5**, new arm vs `daedalus-0.4.0`: no lost defect (baseline ≥3/5 tp, new ≤2/5); median recall, precision and severity accuracy each ≥ baseline median minus noise band; clean-task FPs ≤ baseline max. (parent AC-9)
- **AC-2.** Token gate (bench). Same run: median argus tokens (summed input+output over argus subagent turns via `argus-usage.py`) ≥ 30% below baseline. (parent AC-10)
- **AC-3.** Effort decided by evidence. Probe `effort: medium` on the pinned CLI; ship it only if the AC-1 gate still passes. Record in parent §12. (parent AC-11)
- **AC-4.** Real-PR check. One product PR (300–1,500 lines): new plugin ≤ 40 turns, ≥ 40% fewer summed input tokens, one `rubric.md` read, no lost critical/important vs old. (parent AC-12)
- **AC-5.** Transcript proof of role behavior. Over T15/T16 argus transcripts: one `rubric.md` read and zero rubric-source reads; median re-read ranges ≤ half baseline; turns within soft budget or `not_reviewed` disclosed. (parent AC-6…8 measurement)
<!-- /daedalus:contract:ac -->

## 3. Technical design

Parent plan §§3.10–3.11 and Phase 6 tasks T13–T18.

## 4. Layer tasks

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **E1** Bench arms `daedalus-argus-diet.json` and optional `daedalus-argus-diet-medium.json`; `python3 bench/run.py validate bench/arms`
  - ac: AC-1, AC-3
- [ ] **E2** Effort probe (k=1); keep or drop medium arm
  - ac: AC-3
- [ ] **E3** Bench run k=5 with maintainer budget; fill parent §12 quality/token tables
  - ac: AC-1, AC-2, AC-5
- [ ] **E4** Real-PR check; Skill-tool probe optional
  - ac: AC-4, AC-5
- [ ] **E5** Write decisions into parent §12; set or unset `effort: medium`
  - ac: AC-3
<!-- /daedalus:contract:tasks -->

## 5. Integration and testing

Operator evaluation only (paid). No new hub unit tests required beyond arms validate.

## 6. File changes

<!-- daedalus:contract:files -->
**Create**
- `bench/arms/daedalus-argus-diet.json`
- `bench/arms/daedalus-argus-diet-medium.json` — only if effort probe warrants it

**Modify**
- `docs/plans/argus-token-diet.md` — §12 evaluation notes
- `.claude/agents/argus.md` — only if AC-3 ships `effort: medium`
<!-- /daedalus:contract:files -->

## 7. Dependencies / env

`BENCH_MODEL`, `BENCH_EFFORT`, `--total-budget-usd`, `--t0-verified`; docker/sandbox per bench README. Needs a commit of the Code plan first.

## 8. Design reference

N/A

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI; operator bench/PR evaluation instead
<!-- /daedalus:contract:manual_qa -->
