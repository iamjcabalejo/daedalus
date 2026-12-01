# Daedalus hardening P2b: fail-closed guard and controlled executor

- **Type:** Infrastructure (workflow hub): `lib/policy.py`, `guard.py`, `exec.py`, Playwright pin, browser/WebFetch policy, security tests. Changes the shipped `.claude/` tree and hooks
- **Complexity:** Large. Policy engine, fail-closed hooks, no-shell executor, real-install security cases
- **Estimated effort:** 5–8 engineering days (P2 total 14–22; P2a 4–7, P2c 5–8)
- **Ticket:** none
- **Program plan:** [daedalus-hardening-roadmap.md](daedalus-hardening-roadmap.md) rev 2.1: §5.6, §6.7, §9 P2, D9, D20, corrections C-6, C-8, C-10, C-12, C-13, N1. Roadmap ACs **R-AC-n**; this plan **AC-n**
- **Sibling plans:** [P2a contracts](daedalus-hardening-p2a.md) (lands first), [P2c budgets/lifecycle/benchmark](daedalus-hardening-p2c.md) (lands after; adds budget checks into the same guard/policy APIs). Order: **P2a → P2b → P2c**
- **Depends on:** P2a contracts + generated tool lists; P1a trust/config; P1b evidence writers; P1c runtime admit/finish APIs
- **Findings used:** phase-0 E1–E5, B1–B2, L1, M2, H1, F1–F4, C-6…C-13, N1; threat model T3–T12, T14–T16, T18–T19
- **Metadata:** `Security: critical`. `Performance: critical` for PreToolUse latency (≤ 100 ms p95)
- **Base:** after P2a; plugin stays `0.5.0` until P2c → `0.6.0`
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

**Problem.** Hooks only audit and fail open (F7); PLAN / read-only / test-only / localhost QA limits are prompt-only; test-runner can run arbitrary Bash; Playwright MCP is unpinned (`@latest`); nothing confines browser navigation or WebFetch by policy.

**Audience.** Every session on script and plugin installs; CI security tests; P2c (budgets call into `policy.admit` and guard counters).

**Key functionality.**
1. **`lib/policy.py`:** classify Bash, evaluate Edit/Write/MCP/WebFetch/Agent/SendMessage against contracts + trust + runtime admission; fail closed on load errors.
2. **`guard.py`:** PreToolUse command hooks with `onFailure: "block"`; deny by **exit 2**; matchers per roadmap §6.7; also UserPromptExpansion, SubagentStop, Stop hooks (Stop completion check uses P1c `status`; budget counters stubbed for P2c).
3. **`exec.py`:** profile command by id, no shell when possible, scrubbed env, redaction, `evidence.write_local` intent/outcome; test-runner Bash limited to exec + readonly allowlist.
4. **Pin Playwright MCP**; guard localhost-only browser navigation; WebFetch domain policy ([C] until M1 passes).
5. **Security tests** `test-policy.sh` / `test-guard.sh` / `test-exec.sh` including AC-58 list and top-10 real-install cases.

**Out of scope:** round/token budget numbers and reservation math (P2c fills `lib/budget.py` and wires counters); upgrade/rollback; benchmark; untrusted XML delimiters (P2c); Cursor adapter (P6).

### 1.1 Findings made while planning

| # | Finding | Evidence | Resolution |
|---|---|---|---|
| PF-1 | Invalid JSON + exit 0 never blocks | E3 [V], C-6 | Deny only via exit 2; serialize JSON fully before write; top-level handler → exit 2 |
| PF-2 | SendMessage resumes bypass Agent PreToolUse | C-8 [V] | Matcher + admission check on SendMessage |
| PF-3 | Non-interactive not visible in payload | C-12 | `DAEDALUS_NONINTERACTIVE=1` or `permission_mode=dontAsk` → ask becomes deny |
| PF-4 | Plugin bare role names | N1 | Read-only contract unless `daedalus:<role>` |
| PF-5 | Path payloads are canonical | C-13 | `realpath` both sides |
| PF-6 | Guard must not live in agent frontmatter | C4, C-9 | settings.json / plugin `hooks/hooks.json` only |
| PF-7 | P2c will extend policy.admit and guard counters | Roadmap §6.8 | Export stable hooks: `policy.evaluate`, `policy.admit_spawn`, `guard.record_tool_call`; P2c implements budget body |

---

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** `lib/policy.py` loads contracts, resolved config and trust effective commands. Bash classes per roadmap section 6.7. Edit/Write/NotebookEdit confined with realpath. Self-protection paths denied for agents. Spawns/resumes require runtime admission. Untrusted/unsafe commands denied for subagents. Fail closed on missing/corrupt policy or config or unknown role (E_GUARD_* plus fix; unknown role gets read-only). D20: implementer unknown Bash is allow-and-audit. Maps R-AC-2, R-AC-45. Verify: PT, U.
- **AC-2.** `guard.py` registration: PreToolUse matchers Bash, Edit/Write/NotebookEdit, Agent (also parse Task), SendMessage, mcp__.*, WebFetch, WebSearch; onFailure block. Same hooks in script settings.json and plugin hooks/hooks.json. Also UserPromptExpansion, SubagentStop (usage stub plus P2c reservation release), Stop (H2 completion check). Maps R-AC-2. Verify: U, RI.
- **AC-3.** Exit-2 discipline: injected serialization failure ends exit 2; deny prints rule id and fix on stderr; stdout JSON complete/valid; latency p95 at most 100 ms on fixtures (fail only above 2x). Maps R-AC-2, R-AC-4. Verify: PT-exit2-01, U.
- **AC-4.** Decisions deny/ask/allow per section 6.7. Non-interactive ask becomes deny E_NEEDS_HUMAN. Modes warn/off show banner; evidence enforcement field set. Log denies/asks/errors always; protected allows as metadata; never command text or file content. Maps R-AC-2, R-AC-4. Verify: PT, U.
- **AC-5.** AC-58 security suite in test-policy.sh and test-guard.sh: indirect/complex Bash; traversal/symlinks; untrusted config; concurrent role attribution from P0 A2 fixtures; unknown role/missing policy/corrupt config/unknown tool; exit-2; SendMessage unadmitted deny; both MCP name forms; realpath mismatch; bare role on plugin gets read-only. Top 10 also RI probes. Maps R-AC-58. Verify: PT, RI.
- **AC-6.** `exec.py` run root name with optional files: trust.effective_commands; simple argv without shell; shell-required needs trust then bash -c; env allowlist plus exec.env_passthrough; timeout; redacted tail; evidence.write_local intent then outcome; ro git-log/git-blame/git-show validated. test-runner Bash only exec.py plus readonly allowlist. Maps R-AC-62. Verify: test-exec.sh.
- **AC-7.** Playwright pin and browser scope: pin exact @playwright/mcp version in agent frontmatter, .mcp.json and build; changes only via PR. Guard denies browser navigate/open when URL host is not localhost, 127.0.0.1 or configured mockup host. Accept both MCP name forms (C-10). Maps R-AC-67. Verify: U, PT.
- **AC-8.** WebFetch domain policy from config; matcher registered. Until M1 is verified, matrix cell stays conditional or documented-only; tests use recorded fixtures. Maps R-AC-67. Verify: PT.
- **AC-9.** Honest docs: ARCHITECTURE section 11, README, workflow-contract link guarantees matrix; state what remains prompt-only versus exit-2 enforced. Maps R-AC-5. Verify: D.
- **AC-10.** Hub hygiene: test-policy.sh, test-guard.sh, test-exec.sh in test-all.sh; plugins regenerated; install registers hooks last when possible. Maps R-AC-42. Verify: CI.
- **AC-11.** Operational QA including a live guard deny and an exec run on script and plugin installs. Maps R-AC-66. Verify: OQ.
<!-- /daedalus:contract:ac -->

**Roadmap coverage.** R-AC-2 → AC-1–4. R-AC-4 → AC-3–4. R-AC-5 → AC-9. R-AC-58 → AC-5. R-AC-62 → AC-6. R-AC-67 → AC-7–8. R-AC-42 → AC-10. R-AC-66 → AC-11.

---

## 3. Technical design

### 3.1 Module layout

| Path | Role |
|---|---|
| `.claude/scripts/lib/policy.py` | Pure decisions; no hook I/O |
| `.claude/scripts/lib/unsafe.py` | Extended with indirect/complex detectors (keep keyword heuristic) |
| `.claude/scripts/guard.py` | stdin JSON payload → policy → exit 0/2 |
| `.claude/scripts/exec.py` | CLI executor + evidence |
| `.claude/hooks/` or settings fragments | Registration only |

### 3.2 Guard I/O

- Read one JSON object from stdin (host PreToolUse payload).
- Identify actor: `agent_type` / main-thread mode from UserPromptExpansion cache file under run or session temp.
- Call `policy.evaluate(event) -> Decision(allow|deny|ask, rule_id, message, fix)`.
- ask + noninteractive → deny.
- deny → stderr message, exit 2 (optional valid JSON deny object on stdout if host expects it — still exit 2).
- allow → exit 0, optional audit line to audit log (metadata only).

### 3.3 Admission bridge

Guard asks P1c runtime: is `(run_id, step_id, agent_id|pending spawn)` admitted? Project-manager must `admit` before Agent/SendMessage. Unadmitted → `E_ADMIT_*`.

### 3.4 Interfaces exported to P2c

| API | Purpose |
|---|---|
| `policy.evaluate` | Already includes round-cap hooks returning allow until P2c sets caps |
| `policy.check_spawn_admission(...)` | P2c adds reservation checks inside |
| `guard` SubagentStop handler | Calls into `budget.reconcile` once P2c lands (no-op stub now) |
| `exec.write_local` evidence | Budgets read usage from transcripts; exec evidence stays |

### 3.5 Self-protection paths

Deny agent writes to: `.workflow/runs/**`, `.workflow/config.yml`, `.workflow/profile.json` (except detect-stack), `.claude/settings*.json`, `.claude/hooks/**`, `.claude/scripts/**`, `${CLAUDE_PLUGIN_ROOT}/**`, `~/.claude/plugins/**`, `~/.workflow/**`, managed policy paths. Main thread interactive → ask.

---

## 4. Layer tasks

### Layer: lib (python, ci-cd)

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **T1** Extend lib/unsafe.py and implement lib/policy.py
  - files: `.claude/scripts/lib/unsafe.py`, `.claude/scripts/lib/policy.py`
  - ac: AC-1
- [ ] **T2** guard.py plus hook registration in install/build/settings/hooks.json
  - files: `.claude/scripts/guard.py`, `install.sh`, `scripts/build-plugin.sh`, `.claude/settings.json`, `plugins/daedalus/hooks/hooks.json`
  - ac: AC-2, AC-3, AC-4
  - depends_on: T1
- [ ] **T3** exec.py plus evidence.write_local plus test-runner rewrites
  - files: `.claude/scripts/exec.py`, `.claude/scripts/lib/evidence.py`, `.claude/agents/test-runner.md`, `.claude/commands/project-manager.md`
  - ac: AC-6
  - depends_on: T1
- [ ] **T4** Pin Playwright MCP; browser URL policy; WebFetch policy config keys
  - files: `.claude/agents/qa-tester.md`, `.mcp.json`, `scripts/build-plugin.sh`, `templates/workflow-config.example.yml`, `.claude/scripts/lib/policy.py`
  - ac: AC-7, AC-8
  - depends_on: T2
- [ ] **T5** test-policy.sh, test-guard.sh, test-exec.sh plus fixtures
  - files: `scripts/test-policy.sh`, `scripts/test-guard.sh`, `scripts/test-exec.sh`, `scripts/fixtures/policy/**`, `scripts/fixtures/guard/**`
  - ac: AC-5
  - depends_on: T1, T2, T3
- [ ] **T6** Docs and matrix cell updates for guard/exec
  - files: `ARCHITECTURE.md`, `README.md`, `.claude/skills/workflow-contract/SKILL.md`, `docs/guides/platform-guarantees.md`
  - ac: AC-9
- [ ] **T7** Wire tests into test-all.sh; regenerate plugins
  - files: `scripts/test-all.sh`, `plugins/**`
  - ac: AC-10
  - depends_on: T5
- [ ] **T8** Operational QA
  - files: `docs/qa/daedalus-hardening-p2b-qa-N.md`
  - ac: AC-11
  - depends_on: T2, T3, T4
<!-- /daedalus:contract:tasks -->

**Commands:** `bash scripts/test-all.sh`; never run unsafe profile commands.

---

## 5. Integration and testing

- Critical paths: PreToolUse → policy → exit 2 deny; admit → Agent allow → tools; test-runner → exec.py → local evidence; QA MCP navigate → localhost only.
- Cross-plan: P2c must not fork guard entrypoints; extend stubs only.
- Recorded payloads from `scripts/probes/fixtures/` preferred over hand-written events.

---

## 6. File changes

<!-- daedalus:contract:files -->
**Create**
- `.claude/scripts/lib/policy.py`
- `.claude/scripts/guard.py`
- `.claude/scripts/exec.py`
- `scripts/test-policy.sh`
- `scripts/test-guard.sh`
- `scripts/test-exec.sh`
- `scripts/fixtures/guard/`
- `docs/qa/daedalus-hardening-p2b-qa-N.md`
**Modify**
- `.claude/scripts/lib/unsafe.py`
- `.claude/scripts/lib/evidence.py`
- `.claude/agents/test-runner.md`
- `.claude/agents/qa-tester.md`
- `.claude/commands/project-manager.md`
- `.claude/settings.json`
- `plugins/daedalus/hooks/hooks.json`
- `install.sh`
- `scripts/build-plugin.sh`
- `scripts/test-all.sh`
- `templates/workflow-config.example.yml`
- `.mcp.json`
- `ARCHITECTURE.md`
- `README.md`
- `.claude/skills/workflow-contract/SKILL.md`
- `docs/guides/platform-guarantees.md`
- `plugins/**`
<!-- /daedalus:contract:files -->

---

## 7. Dependencies / env

| Name | Purpose | Required |
|---|---|---|
| `DAEDALUS_NONINTERACTIVE` | ask→deny | Optional (set in CI/bench/`-p`) |
| `DAEDALUS_HOME` | test isolation | Optional |
| `CLAUDE_PROJECT_DIR` | hook context | Host |

Pinned Playwright MCP version chosen at implement time from current stable; recorded in plan notes / BUILD manifest.

## 8. Design reference

N/A: no UI.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — Operational QA replaces UI Manual QA
<!-- /daedalus:contract:manual_qa -->

| # | Steps | Expected |
|---|---|---|
| OQ-1 | Read-only role attempts Write outside scope | Denied; exit 2; reason id |
| OQ-2 | test-runner runs `exec.py run . test` | Evidence local class written |
| OQ-3 | qa-tester navigates to example.com | Denied |
| OQ-4 | Unadmitted Agent spawn | Denied |
| OQ-5 | `guard.mode: warn` session | Banner; evidence enforcement=warn |

## 10. Risks

1. False blocks → start path rules in `warn` where roadmap allows; measure in P2c benchmark.
2. Hook registration half-applied on upgrade → P2c atomic upgrade; this plan documents order.
3. Host version drift → matrix [C] below verified floor (D9).
4. M1 still inconclusive → WebFetch not claimed enforced.

## 11. Next steps

1. Land P2a first.
2. `/clear`, `/project-manager docs/plans/daedalus-hardening-p2b.md`.
3. Then P2c (MVH exit).
