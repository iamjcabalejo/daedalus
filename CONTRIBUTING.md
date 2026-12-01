# Contributing to Daedalus

Thanks for helping improve Daedalus. This hub is a **stack-agnostic Plan → Code → Review → QA workflow** for Claude Code and Cursor. It ships Markdown prompts, stdlib Python/Bash scripts, and the tooling that packages them — not application code.

By participating, you agree to uphold the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

1. Read [README.md](README.md) (install and usage) and [ARCHITECTURE.md](ARCHITECTURE.md) (how the pieces fit).
2. Skim [docs/guides/](docs/guides/README.md) — start with [under the hood](docs/guides/under-the-hood.md), [roles](docs/guides/roles.md), and [Argus / failure modes](docs/guides/argus-and-failure-modes.md); use trust/policy, overlays, and stack-pack guides when your change touches those areas.
3. Prefer a focused PR: one concern, linked to an issue when there is one.

## Development layout

| Path | Role |
|---|---|
| `.claude/` | **Source of truth** — commands, agents (roles), skills (including stack packs), rules, hooks, scripts |
| `cursor-overrides/` | Hand-authored Cursor snippets (mcp, hooks, readonly agents, contract rule) |
| `cursor/.cursor/` | **Generated** Cursor thin layer for script install (`scripts/build-cursor.sh`) — do not edit by hand |
| `plugins/` | **Generated** Claude plugins (`daedalus`, `daedalus-qa` via `build-plugin.sh`) and Cursor plugins (`daedalus-cursor`, `daedalus-cursor-qa` via `build-cursor.sh`) |
| `.claude-plugin/` | **Generated** Claude Code marketplace manifest |
| `.cursor-plugin/` | **Generated** Cursor marketplace manifest |
| `install.sh` | Script install / uninstall (`--cursor` copies the Cursor thin layer) |
| `templates/` | Example config (`workflow-config.example.yml`) |
| `overlays/_template/` | Overlay format only; real overlays are gitignored and never part of this repo |
| `addons/graphify/` | Optional Graphify build skill |
| `scripts/` | Hub checks and builds (`test-all`, `lint-packs`, `check-generic`, `build-plugin`, `build-cursor`, …) |
| `scripts/probes/`, `bench/` | Maintainer tooling — not shipped in plugins |
| `docs/` | Plans, guides, validation, reviews, assets |
| `.github/workflows/` | CI runs `scripts/test-all.sh` |

## Local workflow

1. **Edit the source tree** under `.claude/` (and `cursor-overrides/` when changing Cursor-specific bits). Keep `CLAUDE.md`'s command and role tables in step with `.claude/commands/` and `.claude/agents/`.
2. **Regenerate distributions** after source changes:

   ```bash
   scripts/build-plugin.sh
   scripts/build-cursor.sh
   ```

   Commit the regenerated `plugins/`, `cursor/.cursor/`, `.claude-plugin/` and `.cursor-plugin/`. CI fails if either build is out of date (`--check`).
3. **Run the hub checks** (same suite as CI):

   ```bash
   scripts/test-all.sh
   # optional: scripts/test-all.sh --skip <name>
   ```

4. **Update proof cards** when validation or pack counts change: the README badges under `docs/assets/proof-*.svg` are derived from `docs/validation/` and `.claude/skills/stacks/`.

### Adding a stack pack

Copy `.claude/skills/stacks/_template.md` and follow [docs/guides/adding-a-stack.md](docs/guides/adding-a-stack.md). Rebuild plugins/Cursor afterward.

### Overlays

Team- or org-specific behavior belongs in a **private overlay**, not in this repository. See [docs/guides/writing-an-overlay.md](docs/guides/writing-an-overlay.md). Only `overlays/_template/` is tracked.

## Pull requests

- Open against `main` with a short summary of **why** the change exists.
- Include test or check output for behavior changes (`scripts/test-all.sh` or the specific script you touched).
- Do not commit secrets, real overlays under `overlays/<name>/`, or edited generated trees without regenerating from source.
- Do not commit, push, or open PRs from agent sessions unless a maintainer explicitly asked for that in the request.

## Security-sensitive changes

Changes to trust (`lib/trust.py`), config resolution (`lib/wfconfig.py`), hooks, `install.sh`, the detector, or command allow/deny behavior need extra care. Prefer linking the threat model or hardening plan when relevant (`docs/plans/daedalus-hardening-*.md`). Report vulnerabilities privately — see [SECURITY.md](SECURITY.md).

## License

Contributions are accepted under the [MIT License](LICENSE).
