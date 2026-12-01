# Daedalus hardening P2a: capability contracts, native tool removal, parent precomputes

- **Type:** Infrastructure (workflow hub): machine-readable role contracts, generated agent tool lists, Bash removed from read-only roles, Argus bundle / parent precomputes, P0 probe follow-ups, Claude Code guarantees matrix. Changes the shipped `.claude/` tree
- **Complexity:** Large. Seven contracts, build/install generation, four role rewrites, Argus bundle extensions, probe reruns, matrix generator
- **Estimated effort:** 4–7 engineering days (P2 total 14–22, roadmap §14; P2b 5–8, P2c 5–8)
- **Ticket:** none
- **Program plan:** [daedalus-hardening-roadmap.md](daedalus-hardening-roadmap.md) rev 2.1: §5.5–5.6, §6.6, §6.19, §9 P2, D22, D29 (static/dynamic role half). Roadmap ACs are written **R-AC-n**; this plan's are **AC-n**
- **Sibling plans:** [P2b guard and executor](daedalus-hardening-p2b.md) (runs **after** this plan: consumes contracts and tool lists), [P2c budgets, lifecycle, benchmark](daedalus-hardening-p2c.md) (consumes contracts for admission and maxTurns). Order: **P2a → P2b → P2c**
- **Depends on:** [P1a](daedalus-hardening-p1a.md), [P1b](daedalus-hardening-p1b.md), [P1c](daedalus-hardening-p1c.md) landed (trust, artifacts, runtime). Plugin version stays at P1c's `0.5.0` until P2c bumps to `0.6.0`
- **Findings used:** [daedalus-hardening-phase0.md](daedalus-hardening-phase0.md) (C1, C2, C3, C4, I1, L1/S, M1; corrections C-1, C-2, C-7, C-8, C-9, C-10, N1); [threat model](daedalus-hardening-threat-model.md) T1, T5, T12
- **Metadata:** `Security: critical`. Native tool lists are the first enforcement layer (L2); the guard (P2b) is L3
- **Base:** `main` with P1a/P1b shipped and P1c runtime present; probe fixtures under `scripts/probes/fixtures/claude-2.1.325/`
- **Graph gate:** skipped (no graph)
- **Profile:** root `.` · layer `lib` · packs `ci-cd`, `go`, `iac`, `python`; only `python` and `ci-cd` apply

<!-- daedalus:contract:workflow -->
- **Type:** infrastructure
- **Tier:** critical
- **Security:** critical
- **Performance:** none
<!-- /daedalus:contract:workflow -->

---

## 1. Feature overview

**Problem.** Role limits are still mostly sentences in prompts:
- `argus` keeps Bash (`.claude/agents/argus.md:4`); `qa-tester` only drops Edit/Write/NotebookEdit and inherits other tools (D22);
- no machine-readable contract says what each role may write, run or call;
- `build-plugin.sh` / `install.sh` do not generate `tools` / `disallowedTools` from a single source;
- removed-Bash roles still need data the parent used to gather with shell (C-1): Argus lacks base versions, log/blame and a graph summary in the bundle;
- several P0 probes that P2 cells depend on are still open (C3, C4, I1, L1/S, M1);
- there is no `docs/guides/platform-guarantees.md` (R-AC-60).

**Audience.** Every role and the project-manager; P2b (guard evaluates contracts); P2c (budgets and maxTurns sit on the same contracts); users reading what is enforced vs prompt-only.

**Key functionality.**
1. Seven **capability contracts** (`daedalus.capability/1`) under `.claude/skills/workflow-contract/capabilities/`.
2. **Generated** agent frontmatter `tools` / `disallowedTools` (and qa-tester's explicit `tools` list) from those contracts in `build-plugin.sh` and `install.sh`; `--check` fails on drift.
3. **Bash removed** from argus, qa-tester, tech-stack-researcher and technical-writer (writer keeps Bash only when a profile doc-build command exists, and only through `exec.py run` — that channel lands in P2b; this plan removes Bash and documents the conditional restore).
4. **Parent precomputes / Argus bundle** fields so removed-Bash roles keep working (option (a), D22).
5. **P0 follow-up probe reruns** (C3, C4, I1, L1/S, M1) with fixtures; cells stay [C]/[D] until they pass.
6. **Guarantees matrix** generator for Claude Code script and plugin installs.

**Out of scope:** `guard.py`, `lib/policy.py`, `exec.py` (P2b); budgets, upgrade, benchmark baseline, untrusted delimiters (P2c); Cursor/Codex matrix rows (P6).

### 1.1 Findings made while planning

| # | Finding | Evidence | Resolution in this plan |
|---|---|---|---|
| PF-1 | **`exec.py` cannot feed removed-Bash roles** because it is started through Bash | Roadmap C-1, D22 | Option (a) only in this plan: bundle + parent precompute. Options (b)/(c) only if AC-8 dry runs fail |
| PF-2 | **Plugin agents ignore frontmatter hooks**; tool lists are honored | [V] C1, C2, C4/P, C-9 | Contracts drive `tools`/`disallowedTools` only; no per-agent hooks |
| PF-3 | **Bare role names on plugin installs** are not Daedalus roles | N1 [V] | Contracts and the matrix document prefixed names (`daedalus:<role>`); generation emits plugin-prefixed agent entries |
| PF-4 | **qa-tester inherits tools** without an explicit list | D22, C-2 | Contract lists exact tools including pinned Playwright MCP names in both install forms (C-10); generation writes an explicit `tools:` list |
| PF-5 | **P1c may still be unfinished on some branches** while runtime modules exist | `lib/runtime.py` present; VERSION may lag | Depends-on: P1c AC-14 (0.5.0) must land before this plan's Code; if VERSION is still `0.4.0`, stop and finish P1c first |

---

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
| AC | Criterion | Roadmap | Verification |
|---|---|---|---|
| **AC-1** | **Capability contracts.** Seven JSON files validate as `daedalus.capability/1` (schema un-DRAFTed and frozen): `project-manager`, `implementer`, `test-runner`, `argus`, `qa-tester`, `tech-stack-researcher`, `technical-writer`. Each matches roadmap §6.6 table (fs write globs, commands, tools, outputs, `enforceable` per `claude-script` and `claude-plugin`). Unknown keywords rejected by the schema subset validator | R-AC-45 | S, U (`U-cap-01`…`-07`) |
| **AC-2** | **Generation.** `build-plugin.sh` and `install.sh` write each agent's `tools` / `disallowedTools` (and qa-tester's full `tools` list) from its contract. `build-plugin.sh --check` fails if any agent frontmatter drifts from the contract. Script-install agents under `.claude/agents/` are regenerated the same way (or checked identical) | R-AC-45, R-AC-3 | U (`U-cap-gen-01`…`-04`), CI |
| **AC-3** | **Bash removed.** After generation: argus, qa-tester, tech-stack-researcher have no Bash in `tools` and Bash is in `disallowedTools` (or absent from an explicit allow-list). technical-writer has no Bash unless the hub profile declares a doc-build command (hub does not). Grep test over agents and built `plugins/**` | R-AC-3, D22 | U (`U-cap-nobash-01`), RI dry-run prep |
| **AC-4** | **Argus bundle precomputes (C-1).** `argus-bundle.sh` gains: declared toolchain / base versions for changed roots; `git log` and `git blame` excerpts for changed files (capped); optional graph summary when a graph exists else `"graph": null`. Bundle JSON schema field set documented. `/argus` and project-manager pass the bundle path; argus prompts say "use the bundle, do not shell" | R-AC-3 | U (`U-bundle-precompute-01`…`-05`) |
| **AC-5** | **Parent precomputes for researcher and writer.** `/project-manager` (and `/new-task` / tech-stack flows that spawn them) pass a precomputed profile JSON path and, for the writer, detector + doc-check outputs the parent already ran. Role prompts require reading those files; no Bash | R-AC-3 | U (grep + fixture), OQ |
| **AC-6** | **qa-tester explicit tools + screenshot handoff.** Contract lists Read, Grep, Glob, Skill, and pinned Playwright MCP tool names accepting both `mcp__…` and `mcp__plugin_…` forms (C-10). Parent moves screenshots into the run-scoped folder (documented; P2b enforces browser scope). Pinning the MCP package version is P2b AC-67; this plan only lists the tool names the contract expects | R-AC-3, R-AC-45 | U (`U-cap-qa-tools-01`) |
| **AC-7** | **P0 follow-up probes.** Redesigned cases land and are run on script and plugin installs before dependent cells claim [V]: C3 (`maxTurns`), C4 (split `hooks` vs `permissionMode`), I1 (sandbox), L1 `agent` half on S, M1 (WebFetch). Results append to `docs/plans/daedalus-hardening-phase0.md` and fixtures under `scripts/probes/fixtures/`. A failing or skipped probe leaves the matrix cell [C] or [D] | R-AC-1 (follow-up), R-AC-60 | RI |
| **AC-8** | **Bash-removed dry runs (D22 dynamic).** For each of the four roles, replay a canned brief with Bash removed (headless where possible). Record whether follow-up questions need data the bundle/precompute lacked. Decision: stay on (a), or open a follow-up for (b)/(c) in a rework plan. Count 0.4.0 baseline Bash use per role from existing transcripts or a one-shot baseline arm note (feeds P2c D29) | R-AC-3, D22, D29 | RI, B-note |
| **AC-9** | **Guarantees matrix.** `scripts/gen-platform-guarantees.py` (or `workflow.py doctor`-adjacent helper) writes `docs/guides/platform-guarantees.md` from contracts + probe result JSON. No cell says *enforced* without a passing probe on that install. Inconclusive P0 cells stay [C]/[D] with case ids. ARCHITECTURE §11, README and `workflow-contract` link to it | R-AC-60, R-AC-5 | U (`U-matrix-01`), D |
| **AC-10** | **Policy test fixtures from contracts.** For each declared restriction in each contract, emit one deny-oriented fixture stub under `scripts/fixtures/policy/from-contracts/` (consumed by P2b's `test-policy.sh`). Generation is idempotent and checked in CI | R-AC-45 | U (`U-cap-fixtures-01`) |
| **AC-11** | **Hub hygiene.** `scripts/test-capability.sh` added to `scripts/test-all.sh`; `build-plugin.sh --check`, `check-generic.sh`, `lint-packs.sh` pass; plugins regenerated; docs: ARCHITECTURE §3/§11 (L2 native lists), README safety section, `workflow-contract/SKILL.md` capability section; capability schema description drops "DRAFT" | R-AC-42 | CI, D |
| **AC-12** | **Operational QA** on script and plugin installs (§9), reported in `docs/qa/daedalus-hardening-p2a-qa-N.md` | R-AC-66 | OQ |
<!-- /daedalus:contract:ac -->

**Roadmap coverage.** R-AC-45 → AC-1, 2, 6, 10. R-AC-3 → AC-2–6, 8. R-AC-60 → AC-7, 9. R-AC-5 → AC-9. R-AC-1 follow-ups → AC-7. R-AC-42 → AC-11. R-AC-66 → AC-12.

---

## 3. Technical design

### 3.1 Contract files

Path: `.claude/skills/workflow-contract/capabilities/<role>.json`.

Content follows roadmap §6.6 example. Writer `commands` empty unless later restored via exec. `enforceable.claude-script` / `claude-plugin` values use only: `native`, `hook`, `sandbox-if-enabled`, `prompt`, `unsupported`, `unverified`.

### 3.2 Generation algorithm

1. Load all contracts; validate.
2. For each role agent file (script tree and plugin tree): replace YAML frontmatter `tools` / `disallowedTools` (and for qa-tester the full `tools` list) from `contract.tools`. Tools not in the host default allow-list that must be blocked go to `disallowedTools` when using subtractive style; qa-tester is always additive explicit list.
3. `--check` mode: diff expected vs on-disk frontmatter; exit non-zero on drift.
4. Fixture generator: one JSON payload stub per (role, restriction) for P2b.

### 3.3 Argus bundle extensions

Extend `argus-bundle.sh` / `bundle.json`:
- `toolchain`: map of root → version strings from pack-declared tools when detectable, else null
- `history`: per changed file, last N log lines + blame summary (byte-capped)
- `graph_summary`: short text or null

Parent never asks argus to run git.

### 3.4 Interfaces this plan exports

| Interface | Consumer |
|---|---|
| `capabilities/*.json` | P2b `lib/policy.py`, P2c budgets/maxTurns, matrix generator |
| Generated agent frontmatter | Host L2 enforcement; P2b assumes lists match contracts |
| `scripts/fixtures/policy/from-contracts/**` | P2b `test-policy.sh` |
| Extended `bundle.json` | argus role; P2b does not parse it |
| `docs/guides/platform-guarantees.md` | Docs; P2b/P2c update cells when their probes land |
| Probe result appendices | P2b WebFetch/sandbox claims; P2c maxTurns |

### 3.5 Platform facts

| Fact | Tag | Use |
|---|---|---|
| Tool lists enforced; removed tool → "No such tool available" | [V] C1, C2 | AC-3 |
| Plugin agents ignore hooks / permissionMode | [V] C4/P, C-9 | No frontmatter hooks |
| MCP names differ by install | [V] C-10 | qa-tester contract |
| maxTurns / sandbox / WebFetch / L1-S agent | open or [C] | AC-7 before [V] claims |

---

## 4. Layer tasks

### Layer: lib (python, ci-cd)

- **Root(s):** `.`
- **Needs:** P1b schema registry; P1c not required for contracts alone but required before OQ that runs `/project-manager`
- **Produces:** §3.4 interfaces for P2b/P2c

<!-- daedalus:contract:tasks layer=lib roots=. packs=python,ci-cd -->
- [ ] **T1** Freeze capability.schema.json (drop DRAFT); add seven contract JSON files per section 6.6
  - files: `.claude/skills/workflow-artifacts/schemas/capability.schema.json`, `.claude/skills/workflow-contract/capabilities/project-manager.json`, `.claude/skills/workflow-contract/capabilities/implementer.json`, `.claude/skills/workflow-contract/capabilities/test-runner.json`, `.claude/skills/workflow-contract/capabilities/argus.json`, `.claude/skills/workflow-contract/capabilities/qa-tester.json`, `.claude/skills/workflow-contract/capabilities/tech-stack-researcher.json`, `.claude/skills/workflow-contract/capabilities/technical-writer.json`
  - ac: AC-1
- [ ] **T2** Generator library plus CLI hook in build-plugin.sh / install.sh / --check
  - files: `.claude/scripts/lib/capabilities.py`, `scripts/build-plugin.sh`, `install.sh`, `.claude/agents/argus.md`, `.claude/agents/qa-tester.md`, `.claude/agents/tech-stack-researcher.md`, `.claude/agents/technical-writer.md`, `.claude/agents/implementer.md`, `.claude/agents/test-runner.md`
  - ac: AC-2, AC-3, AC-6
  - depends_on: T1
- [ ] **T3** Extend argus-bundle.sh and argus / project-manager brief text for bundle-only review
  - files: `.claude/scripts/argus-bundle.sh`, `.claude/commands/argus.md`, `.claude/commands/project-manager.md`, `.claude/agents/argus.md`
  - ac: AC-4
- [ ] **T4** Parent precomputes for researcher and writer; update agent prompts
  - files: `.claude/commands/project-manager.md`, `.claude/agents/tech-stack-researcher.md`, `.claude/agents/technical-writer.md`
  - ac: AC-5
- [ ] **T5** P0 probe case updates and maintainer rerun notes
  - files: `scripts/probes/cases/**`, `docs/plans/daedalus-hardening-phase0.md`
  - ac: AC-7
- [ ] **T6** Dry-run harness notes and baseline Bash-count procedure
  - files: `docs/plans/daedalus-hardening-phase0.md`, `bench/README.md`
  - ac: AC-8
  - depends_on: T2, T3, T4
- [ ] **T7** gen-platform-guarantees plus links from ARCHITECTURE README workflow-contract
  - files: `.claude/scripts/gen-platform-guarantees.py`, `docs/guides/platform-guarantees.md`, `ARCHITECTURE.md`, `README.md`, `.claude/skills/workflow-contract/SKILL.md`
  - ac: AC-9
  - depends_on: T1, T5
- [ ] **T8** Emit policy fixtures from contracts
  - files: `.claude/scripts/lib/capabilities.py`, `scripts/fixtures/policy/from-contracts/**`
  - ac: AC-10
  - depends_on: T1
- [ ] **T9** scripts/test-capability.sh, wire test-all.sh, regenerate plugins
  - files: `scripts/test-capability.sh`, `scripts/test-all.sh`, `plugins/**`
  - ac: AC-11
  - depends_on: T1, T2, T8
- [ ] **T10** Operational QA write-up
  - files: `docs/qa/daedalus-hardening-p2a-qa-N.md`
  - ac: AC-12
  - depends_on: T2, T3, T4, T7
<!-- /daedalus:contract:tasks -->

**Tests:** Python unittest under Bash wrappers in `test-capability.sh` for every `U-cap-*` and `U-bundle-precompute-*` id; matrix golden fragment test; grep tests for Bash absence.

**Commands:** `bash scripts/test-all.sh` (trusted after `/setup`); `bash -n` lint; `scripts/build-plugin.sh --check`.

---

## 5. Integration and testing

- Critical path: contracts → generated frontmatter → host rejects Bash → roles use bundle/precompute → matrix cells honest.
- Cross-plan: P2b must not hand-edit agent `tools` lines; only the generator may.
- Probe reruns are maintainer-gated; CI still passes if results files mark inconclusive.

---

## 6. File changes

<!-- daedalus:contract:files -->
**Create**
- `.claude/skills/workflow-contract/capabilities/project-manager.json`
- `.claude/skills/workflow-contract/capabilities/implementer.json`
- `.claude/skills/workflow-contract/capabilities/test-runner.json`
- `.claude/skills/workflow-contract/capabilities/argus.json`
- `.claude/skills/workflow-contract/capabilities/qa-tester.json`
- `.claude/skills/workflow-contract/capabilities/tech-stack-researcher.json`
- `.claude/skills/workflow-contract/capabilities/technical-writer.json`
- `.claude/scripts/lib/capabilities.py`
- `.claude/scripts/gen-platform-guarantees.py`
- `scripts/test-capability.sh`
- `scripts/fixtures/policy/from-contracts/`
- `docs/guides/platform-guarantees.md`
- `docs/qa/daedalus-hardening-p2a-qa-N.md`
**Modify**
- `.claude/skills/workflow-artifacts/schemas/capability.schema.json`
- `.claude/agents/argus.md`
- `.claude/agents/qa-tester.md`
- `.claude/agents/tech-stack-researcher.md`
- `.claude/agents/technical-writer.md`
- `.claude/agents/implementer.md`
- `.claude/agents/test-runner.md`
- `.claude/commands/argus.md`
- `.claude/commands/project-manager.md`
- `.claude/commands/manual-test.md`
- `.claude/scripts/argus-bundle.sh`
- `scripts/build-plugin.sh`
- `install.sh`
- `scripts/test-all.sh`
- `scripts/probes/cases/**`
- `docs/plans/daedalus-hardening-phase0.md`
- `ARCHITECTURE.md`
- `README.md`
- `.claude/skills/workflow-contract/SKILL.md`
- `plugins/**` — generated
<!-- /daedalus:contract:files -->

---

## 7. Dependencies / env

- Python 3.8+ stdlib, Bash, Git, Claude Code ≥ 2.1.325 for RI probes.
- No new packages. Playwright pin is P2b.
- Env: `DAEDALUS_HOME` for throwaway OQ; probe harness vars as today.

## 8. Design reference

N/A: no UI.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI-observable AC; Operational QA (R-AC-66) applies instead
<!-- /daedalus:contract:manual_qa -->

| # | Mode | Steps | Expected |
|---|---|---|---|
| OQ-1 | S and P | Spawn argus on a fixture diff | No Bash tool available; review completes using bundle fields |
| OQ-2 | S and P | Spawn qa-tester with MCP listed | Explicit tools only; no Bash |
| OQ-3 | S and P | Spawn tech-stack-researcher | Receives profile path; no Bash |
| OQ-4 | S and P | `build-plugin.sh --check` after hand-editing an agent tools line | Non-zero exit |
| OQ-5 | Maintainer | Run AC-7 probe reruns | Results filed; matrix regenerated |

## 10. Risks

1. Dry runs show bundle gaps → rework for (b)/(c); do not silently restore Bash.
2. Probe flakiness → keep [C]/[D]; never claim enforced.
3. Frontmatter churn vs Cursor overrides → P6 owns Cursor; this plan only Claude Code trees.
4. P1c incomplete → block Code until 0.5.0 hygiene AC lands (PF-5).

## 11. Next steps

1. Finish P1c if VERSION / plugin is not yet `0.5.0`.
2. `/clear`, then `/project-manager docs/plans/daedalus-hardening-p2a.md`.
3. Then P2b, then P2c (MVH).
