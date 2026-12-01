# Grok Build overrides (hand-authored)

Snippets fed into `scripts/build-grok-build.sh`. Edit these; regenerate `grok-build/.cursor/`, `grok/.grok/`, and `plugins/daedalus-grok-build*` (never hand-edit the generated trees).

| File | Becomes |
|---|---|
| `workflow-contract.mdc` | `grok-build/.cursor/rules/workflow/workflow-contract.mdc` and `grok/.grok/rules/workflow-contract.md` |
| `mcp.json` | `grok-build/.cursor/mcp.json` (Playwright for thin-layer QA) |
| `hooks.json` | `grok-build/.cursor/hooks.json` (fallback `sessionStart` when Claude-settings import is off) |
| `agents/*.md` | Readonly agent overrides for the thin layer |

Everything else under `grok-build/.cursor/` and the Grok Build marketplace plugins is generated from `.claude/`. End users should install the **Grok Build Plugin** (`plugins/daedalus-grok-build` via `.cursor-plugin/marketplace.json` or `~/.cursor/plugins/local`); the thin layer is the script-install fallback.

**Agents Window vs Terminal UI:** `.mdc` rules under `.cursor/rules` drive the Agents Window; the Terminal UI loads `*.md` under `.grok/rules/` (and does not read `.mdc`). `build-grok-build.sh` emits the always-apply dual-surface set only. Details: [docs/guides/grok-build.md](../docs/guides/grok-build.md).
