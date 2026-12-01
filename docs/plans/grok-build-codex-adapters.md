# Grok Build + Codex adapters

Refresh the Cursor distribution for the Grok Build rebrand and docs.grok.com standards (Terminal UI dual-surface rules), and ship a Codex packaging adapter from the same `.claude/` sources. Enforcement claims stay probe-gated.

**Profile:** root `.` · layer `lib` · packs `ci-cd`, `go`, `iac`, `python`  
**Graph gate:** skipped (no graph on disk)  
**UI:** N/A (`ui.present: false`)

<!-- daedalus:contract:workflow -->
- **Type:** infrastructure
- **Tier:** standard
- **Security:** none
- **Performance:** none
<!-- /daedalus:contract:workflow -->

## 1. Feature overview

**Problem.** Cursor was rebranded as Grok Build (2026-11-30). Hub docs and marketplace copy still say Cursor; Terminal UI needs `.grok/rules/*.md` dual-surface copies; Codex packaging (D7) was never generated from `.claude/`.

**Audience.** Hub maintainers; users installing Daedalus on Grok Build or Codex.

**Key functionality.** Dual-surface Grok TUI rules; Grok Build rebrand (paths unchanged); `build-codex.sh` + `install.sh --codex`; probe host `grok` alias; spike guide with enforcement limits.

**Out of scope.** `.grok/workflows`; Agent Plugins root-`plugin.json` dual format; renaming `daedalus-grok-build*` dirs; claiming Codex/Grok guard parity without probes.

## 2. Acceptance criteria

<!-- daedalus:contract:ac -->
- **AC-1.** User-facing docs and plugin marketplace strings say Grok Build; install paths still `.cursor*` / `daedalus-grok-build*`.
- **AC-2.** `build-grok-build.sh` emits dual-surface `.grok/rules/*.md` for always-apply contract rules; `--check` and install copy them.
- **AC-3.** Plugin/hooks/mcp generation matches current Grok Build plugin reference (`${CURSOR_PLUGIN_ROOT}`, `.cursor-plugin` layout).
- **AC-4.** `build-codex.sh` generates `AGENTS.md`, `.agents/skills`, `.codex/hooks.json`; `install.sh --codex` installs them; CI `--check` fails on drift.
- **AC-5.** Codex/Grok guide documents spike limits; ARCHITECTURE D7/D3 updated; no false enforced claims without probes.
- **AC-6.** Probe harness accepts `grok` as Cursor-dialect alias; K1/K2 remain docs-only until CLIs are available.
<!-- /daedalus:contract:ac -->

## 3. Technical design

- Keep `.cursor-plugin` / `~/.cursor/plugins/local` (official Grok Build plugin layout).
- Emit small always-apply set only into `grok/.grok/rules/*.md` (TUI loads every `*.md` every session).
- Codex: packaging from `.claude/` + `codex-overrides/`; never write `~/.codex`.
- Probe: `HOST_ALIASES["grok"] = "cursor"`; binary prefers `grok` then `agent`.

## 4. Layer tasks

### Layer: lib (ci-cd, python)

<!-- daedalus:contract:tasks layer=lib roots=. packs=ci-cd,python -->
- [ ] **T1** Dual-surface Grok rules + rebrand in build-cursor and docs
  - files: `scripts/build-grok-build.sh`, `install.sh`, `grok-build-overrides/workflow-contract.mdc`, `README.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `docs/guides/grok-build.md`, `grok/.grok/`
  - ac: AC-1, AC-2, AC-3
- [ ] **T2** Codex packaging generator, install flag, spike guide
  - files: `scripts/build-codex.sh`, `codex-overrides/`, `codex/`, `install.sh`, `docs/guides/codex-adapter.md`, `ARCHITECTURE.md`, `scripts/test-all.sh`, `CONTRIBUTING.md`
  - ac: AC-4, AC-5
  - depends_on: T1
- [ ] **T3** Probe grok host alias and hub checks
  - files: `scripts/probes/probelib.py`, `scripts/probes/run-probes.sh`, `scripts/probes/redact.py`, `scripts/probes/README.md`, `scripts/test-probes.sh`
  - ac: AC-6
  - depends_on: T1, T2
<!-- /daedalus:contract:tasks -->

## 5. Integration and testing

- `scripts/build-grok-build.sh --check` and `scripts/build-codex.sh --check` in `scripts/test-all.sh`
- Probe dry-runs: `--host cursor`, `--host grok`, `--host codex`
- Trusted: `bash scripts/test-all.sh`

## 6. File changes

<!-- daedalus:contract:files -->
**Create**
- `docs/plans/grok-build-codex-adapters.md` — this plan
- `docs/guides/grok-build.md` — Agents Window vs Terminal UI
- `docs/guides/codex-adapter.md` — packaging vs enforcement spike
- `grok/.grok/rules/` — generated TUI dual-surface rules
- `codex/` — generated Codex packaging tree
- `codex-overrides/` — hand-authored Codex snippets when needed
- `scripts/build-codex.sh` — Codex generator + `--check`

**Modify**
- `scripts/build-grok-build.sh` — emit `grok/.grok/rules`, Grok Build marketplace copy
- `install.sh` — `--grok` alias, copy `.grok/`, `--codex`
- `scripts/test-all.sh` — `build-codex --check`
- `scripts/probes/probelib.py` — `grok` host alias
- `scripts/probes/run-probes.sh` — host help text
- `scripts/probes/redact.py` — host choices
- `scripts/probes/README.md` — grok host
- `scripts/test-probes.sh` — grok dry-run coverage
- `README.md` — Grok Build section
- `ARCHITECTURE.md` — D3/D7 and status
- `CONTRIBUTING.md` — rebuild steps
- `grok-build-overrides/workflow-contract.mdc` — Grok Build wording
- `grok-build-overrides/README.md` — dual-surface note
<!-- /daedalus:contract:files -->

## 7. Dependencies / env

No new packages. Optional maintainer CLIs: `grok` / `agent` (K1), `codex` (K2).

## 8. Design reference

No visual change.

## 9. Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI-observable AC
<!-- /daedalus:contract:manual_qa -->

## 10. Risks

- TUI always loads every `.grok/rules` file — emit only always-apply contract rules.
- Branding vs path stability — rename copy only.
- Codex hooks need project trust — document; probes stay docs-only without CLI.

## 11. Next steps

Run `/project-manager docs/plans/grok-build-codex-adapters.md` (or implement in this session per the approved plan).
