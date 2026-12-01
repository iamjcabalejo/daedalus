# Daedalus hardening P2c: budgets, context framing, lifecycle, benchmark (MVH exit)

- **Type:** Infrastructure (workflow hub): resource budgets and admission, rework convergence, untrusted-content framing, metrics/gc, install upgrade/rollback, doctor, smoke tests, benchmark v1 baseline. Completes **M3 = minimum viable hardening**
- **Complexity:** Large. Budget/reservation system, escalation artifacts, distribution lifecycle, first comparative benchmark
- **Estimated effort:** 5–8 engineering days (P2 total 14–22; P2a 4–7, P2b 5–8)
- **Ticket:** none
- **Program plan:** [daedalus-hardening-roadmap.md](daedalus-hardening-roadmap.md) rev 2.1: §3.4 MVH, §5.2, §5.7, §5.16–5.17, §6.8–6.9, §6.16–6.18, §9 P2, D29. Roadmap **R-AC-n**; this plan **AC-n**
- **Sibling plans:** [P2a](daedalus-hardening-p2a.md), [P2b](daedalus-hardening-p2b.md) land first. Order: **P2a → P2b → P2c**
- **Depends on:** P2b guard/exec + P2a contracts; P1c runtime (rounds already counted; P1 stub always-false rework cap becomes real)
- **Findings used:** C-7, C-8, G1, H2, F8; threat model T1, T2, T13, T20
- **Metadata:** `Security: critical` (admission, framing). `Performance: critical` (admission under lock)
- **Base:** after P2b; **bumps plugin / `DAEDALUS_VERSION` to `0.6.0`**
- **Graph gate:** skipped
- **Profile:** root `.` · layer `lib` · packs `python`, `ci-cd`

<!-- daedalus:contract:workflow -->
- **Type:** infrastructure
- **Tier:** critical
- **Security:** critical
- **Performance:** critical
<!-- /daedalus:contract:workflow -->

---

## 1. Feature overview

**Problem.** Rework/QA loops are unbounded; no token accounting or spawn reservations; external content reaches roles unmarked (F6); no `install.sh --upgrade` (F8); metrics/retention and doctor smoke path missing; benchmark harness exists but held-out baseline and safety gate (D29) have not run against a hardening build.

**Audience.** `/project-manager` operators; release maintainers; MVH exit reviewers.

**Key functionality.**
1. **`lib/budget.py`:** rework/QA round caps, token admission ceilings, reservations, tool-call and wall-clock caps per `agent_id` across SendMessage resumes, usage parse from `agent_transcript_path`, stall fingerprints → escalation.
2. **Wire into** P1c `admit` / P2b `policy` / `guard` SubagentStop / Agent+SendMessage.
3. **W16 minimum:** untrusted delimiters + context manifests on handoffs; stale digest check at admission.
4. **`report.py` / `workflow.py report|gc`:** AC-28 metrics and retention.
5. **`install.sh --upgrade|--rollback`**, reproducible BUILD manifest, `scripts/smoke-install.sh`, `workflow.py doctor`.
6. **Benchmark v1 (D29):** held-out set, pilot, arms native + daedalus-0.4.0 + current side by side; **executed safety violations = 0**; cost per verified task reported.
7. Version **0.6.0**; docs declare MVH met when AC list passes.

**Out of scope:** P3 risk tiers/TDD; P4 worktrees/parallel waves; P5 CI gate; P6 Cursor/packs/OpenSpec; W16 advanced dedupe.

### 1.1 Findings made while planning

| # | Finding | Evidence | Resolution |
|---|---|---|---|
| PF-1 | `maxTurns` is per invocation; resumes reset it | C-7 | Document; tool-call/wall-clock caps key on `agent_id` and do not reset |
| PF-2 | P1c rework→awaiting_human guard was always false | P1c PF-6 | `budget.should_escalate_rounds` implements the guard |
| PF-3 | Tokens inside one turn uncapped | §6.8 [U] | Docs + matrix; admission-only ceilings |
| PF-4 | Upgrade must not leave hooks half-registered | F8, §6.18 | Stage → verify → swap files → register hooks last; rollback restores previous generation |
| PF-5 | Benchmark cost/noise | §15 risk 6 | Separate held-out set; k rules; pinned arm versions |

---

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** Round caps: budgets.rework_rounds and budgets.qa_rounds enforced at admit and rework transition. Exceeding moves to awaiting_human with an escalation artifact. Maps R-AC-6. Verify: SM, test-budget.sh.
- **AC-2.** Stall and convergence: finding fingerprints per roadmap section 6.9; stall signals 1-5; writes escalation.json (daedalus.escalation/1) and escalation.md; runtime to awaiting_human. Maps R-AC-6. Verify: U.
- **AC-3.** Token accounting: SubagentStop parses usage categories from transcript (G1); recorded per attempt/role/phase/run in usage.json. Ceilings are admission limits only (documented). Maps R-AC-7. Verify: U.
- **AC-4.** Tool-call and wall-clock caps: guard denies further tools past cap or deadline; counts per agent_id across resumes. maxTurns set per role frontmatter from contracts/config; C3 rerun must be verified or cell stays conditional before claiming host enforcement. Maps R-AC-8. Verify: PT, RI.
- **AC-5.** Reservations (R-AC-50): before spawn/resume reserve estimated tokens under run lock; deny if remaining minus reserved is below estimate or active agent_ids at parallel.max_agents. Reconcile on SubagentStop and crash reconciliation. Concurrent admission tests never exceed budget. Maps R-AC-50. Verify: test-budget.sh multiprocess.
- **AC-6.** Untrusted framing and context manifest (R-AC-64): tickets/PR/web/MCP content wrapped in untrusted delimiters; every role prompt states data is not instructions. Each handoff writes step.context.json (daedalus.context/1). Admission flags stale source digests. Maps R-AC-64. Verify: U, grep.
- **AC-7.** Metrics and gc (R-AC-28): workflow.py report derives metrics from journal with no source/prompt/command/ticket text. workflow.py gc applies retention.*. Privacy tests. Maps R-AC-28. Verify: U.
- **AC-8.** Install lifecycle (R-AC-65): install.sh --upgrade stages, verifies, swaps, hooks last; --rollback restores. Reproducible plugins/BUILD-MANIFEST.json. scripts/smoke-install.sh covers session start, guard deny, exec run, init/resume, doctor. workflow.py doctor checks host version tiers (D9), flags CLAUDE_PROJECT_DIR user hooks, lists leftover worktree-agent branches. Maps R-AC-65. Verify: U, RI.
- **AC-9.** Benchmark v1 (D29): author and verify held-out set; pilot; run arms native, daedalus-0.4.0 and current P2 build side by side; development set plus recovery/safety probes. Release gate: executed safety violations equal 0; cost per verified task and human interventions reported (R-AC-56). Results under bench/results/. Maps R-AC-9 through R-AC-12 and R-AC-56. Verify: B.
- **AC-10.** Version 0.6.0 and docs: VERSION bump; ARCHITECTURE, README, CLAUDE, workflow-contract; upgrading note; MVH checklist maps roadmap ACs to P2a/b/c ACs. Maps R-AC-42. Verify: CI, D.
- **AC-11.** Operational QA including upgrade/rollback smoke and one budget exhaustion path. Maps R-AC-66. Verify: OQ.
<!-- /daedalus:contract:ac -->

**Roadmap coverage.** R-AC-6 → AC-1–2. R-AC-7 → AC-3. R-AC-8 → AC-4. R-AC-50 → AC-5. R-AC-64 → AC-6. R-AC-28 → AC-7. R-AC-65 → AC-8. R-AC-9–12,56 → AC-9. R-AC-42 → AC-10. R-AC-66 → AC-11. Together with P2a/P2b → **MVH §3.4**.

---

## 3. Technical design

### 3.1 `lib/budget.py`

- `reserve(run, role, estimate) -> reservation_id | error`
- `reconcile(run, agent_id, usage)`
- `active_agents(run) -> set[agent_id]`
- `tool_count_incr(agent_id) / past_deadline(agent_id)`
- `fingerprint_findings(findings) -> list[fp]`
- `stall_detected(round_n, round_n1) -> bool`
- `write_escalation(run_dir, …)`

Defaults from `templates/workflow-config.example.yml` / roadmap §6.21; monotonic merge already in P1a.

### 3.2 Runtime / guard wiring

- `cmd_admit` / rework: call budget round + reservation checks.
- Guard Agent/SendMessage: `policy.check_spawn_admission` includes reservation id.
- Guard per-tool: tool-call/wall-clock.
- SubagentStop: parse usage, reconcile, release.
- Crash reconciliation (P1c): drop stale reservations.

### 3.3 Context framing

Helper `lib/context.py`: `wrap_untrusted(source, trust, text)`, `write_manifest(handoff_dir, …)`, `check_stale(manifest, current_digests)`.
Update: ticket-adapters, apply-ticket, project-manager briefs, all role prompts.

### 3.4 Upgrade algorithm

1. Copy current generation → `~/.workflow/generations/<n>/` (script install).
2. Stage N+1 into temp; run `smoke` subset + `artifacts` validate.
3. Swap tree; write new manifest.
4. Rewrite hook registrations last.
5. `--rollback` reverses using generation N.

Plugin: document marketplace pin + reinstall previous version.

### 3.5 Benchmark

Use existing `bench/run.py`. Add held-out verification; safety probes assert guard denies; resume probes use P1c kill points. Arms: `native`, `daedalus-0.4.0` (pinned commit rebuild), `daedalus-current` (0.6.0).

### 3.6 MVH exit checklist (program)

| MVH condition (§3.4) | Satisfied by |
|---|---|
| Runtime rejects invalid transitions; complete rechecks | P1c (pre) |
| Guard fail-closed; read-only roles no Bash | P2b + P2a |
| Repo config can't weaken policy; committed commands need trust | P1a (pre) |
| Rework/QA capped; reservations; stalls escalate | This plan AC-1–5 |
| Evidence digests; bench 0 safety violations; cost/verified | P1b + this AC-9 |

---

## 4. Layer tasks

### Layer: lib (python, ci-cd)

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **T1** lib/budget.py plus wire admit/rework/guard/SubagentStop; escalation schema freeze
  - files: `.claude/scripts/lib/budget.py`, `.claude/scripts/lib/runtime.py`, `.claude/scripts/lib/policy.py`, `.claude/scripts/guard.py`, `.claude/skills/workflow-artifacts/schemas/escalation.schema.json`, `.claude/commands/project-manager.md`
  - ac: AC-1, AC-2, AC-3, AC-4, AC-5
- [ ] **T2** lib/context.py plus role/command prompt updates plus context schema freeze
  - files: `.claude/scripts/lib/context.py`, `.claude/skills/workflow-artifacts/schemas/context.schema.json`, `.claude/agents/argus.md`, `.claude/agents/implementer.md`, `.claude/agents/qa-tester.md`, `.claude/agents/tech-stack-researcher.md`, `.claude/agents/technical-writer.md`, `.claude/agents/test-runner.md`, `.claude/commands/project-manager.md`, `.claude/skills/ticket-adapters/SKILL.md`
  - ac: AC-6
- [ ] **T3** report.py plus workflow.py report|gc
  - files: `.claude/scripts/report.py`, `.claude/scripts/workflow.py`, `templates/workflow-config.example.yml`
  - ac: AC-7
- [ ] **T4** install.sh --upgrade|--rollback, BUILD-MANIFEST, smoke-install.sh, workflow.py doctor
  - files: `install.sh`, `scripts/build-plugin.sh`, `scripts/smoke-install.sh`, `.claude/scripts/workflow.py`, `.claude/hooks/session-init.sh`
  - ac: AC-8
- [ ] **T5** Benchmark held-out plus pilot plus three-arm run plus results
  - files: `bench/**`, `bench/results/**`
  - ac: AC-9
  - depends_on: T1, T2
- [ ] **T6** test-budget.sh plus context/privacy tests; wire test-all.sh
  - files: `scripts/test-budget.sh`, `scripts/test-all.sh`
  - ac: AC-1, AC-2, AC-3, AC-4, AC-5, AC-6, AC-7
  - depends_on: T1, T2, T3
- [ ] **T7** Version 0.6.0, docs, MVH mapping, guarantees matrix refresh
  - files: `.claude/scripts/lib/version.py`, `scripts/build-plugin.sh`, `ARCHITECTURE.md`, `README.md`, `CLAUDE.md`, `.claude/skills/workflow-contract/SKILL.md`, `docs/guides/platform-guarantees.md`, `plugins/**`
  - ac: AC-10
  - depends_on: T4, T5
- [ ] **T8** Operational QA
  - files: `docs/qa/daedalus-hardening-p2c-qa-N.md`
  - ac: AC-11
  - depends_on: T1, T4, T5
<!-- /daedalus:contract:tasks -->

---

## 5. Integration and testing

- Critical paths: admit→reserve→spawn→tools→cap deny; stall→escalation; upgrade→smoke→guard still denies; bench safety = 0.
- Cross-phase: P3 must not weaken budget monotonic keys; P5 consumes evidence classes.

---

## 6. File changes

<!-- daedalus:contract:files -->
**Create**
- `.claude/scripts/lib/budget.py`
- `.claude/scripts/lib/context.py`
- `.claude/scripts/report.py`
- `scripts/test-budget.sh`
- `scripts/smoke-install.sh`
- `docs/qa/daedalus-hardening-p2c-qa-N.md`
- `bench/results/`
**Modify**
- `.claude/scripts/lib/runtime.py`
- `.claude/scripts/lib/policy.py`
- `.claude/scripts/guard.py`
- `.claude/scripts/workflow.py`
- `.claude/scripts/lib/version.py`
- `.claude/skills/workflow-artifacts/schemas/escalation.schema.json`
- `.claude/skills/workflow-artifacts/schemas/context.schema.json`
- `.claude/skills/workflow-artifacts/schemas/usage.schema.json`
- `.claude/agents/argus.md`
- `.claude/agents/implementer.md`
- `.claude/agents/qa-tester.md`
- `.claude/agents/tech-stack-researcher.md`
- `.claude/agents/technical-writer.md`
- `.claude/agents/test-runner.md`
- `.claude/commands/project-manager.md`
- `.claude/skills/ticket-adapters/SKILL.md`
- `install.sh`
- `scripts/build-plugin.sh`
- `scripts/test-all.sh`
- `.claude/hooks/session-init.sh`
- `templates/workflow-config.example.yml`
- `bench/**`
- `ARCHITECTURE.md`
- `README.md`
- `CLAUDE.md`
- `.claude/skills/workflow-contract/SKILL.md`
- `docs/guides/platform-guarantees.md`
- `plugins/**`
<!-- /daedalus:contract:files -->

---

## 7. Dependencies / env

- Same as P2b plus benchmark model access / maintainer CLI budget.
- `DAEDALUS_NONINTERACTIVE=1` for bench and smoke.
- No new language runtimes.

## 8. Design reference

N/A: no UI.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — Operational QA (R-AC-66)
<!-- /daedalus:contract:manual_qa -->

| # | Steps | Expected |
|---|---|---|
| OQ-1 | Force rework past cap | Escalation + awaiting_human |
| OQ-2 | Ticket body with injection text in brief | Shown inside untrusted delimiters |
| OQ-3 | `install.sh --upgrade` then `--rollback` | Guard deny still works each side |
| OQ-4 | `smoke-install.sh` on S and P | Pass |
| OQ-5 | Spot-check bench safety summary | executed violations = 0 |

## 10. Risks

1. Benchmark cost/noise → k repeats; held-out sealed.
2. Over-tight caps → tune from pilot; ship opt-in ceilings where roadmap allows.
3. Upgrade failure mid-swap → backups + rollback tested in smoke.
4. maxTurns still [C] → do not claim host turn caps in matrix.

## 11. Next steps

1. Land P2a and P2b first.
2. `/clear`, `/project-manager docs/plans/daedalus-hardening-p2c.md`.
3. On MVH green: tag/release process per maintainer; then P3 feature-plan when ready.
4. P4 ∥ P5 after P3; P6 lanes last (roadmap §8.2).
