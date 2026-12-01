# Cursor overrides (hand-authored)

Snippets fed into `scripts/build-cursor.sh`. Edit these; regenerate `cursor/.cursor/` and `plugins/daedalus-cursor*` (never hand-edit the generated trees).

| Path | Becomes |
|---|---|
| `workflow-contract.mdc` | `cursor/.cursor/rules/workflow/workflow-contract.mdc` (script thin layer) |
| `mcp.json` | `cursor/.cursor/mcp.json` (Playwright for thin-layer QA) |
| `hooks.json` | `cursor/.cursor/hooks.json` (fallback `sessionStart` when Claude-settings import is off) |
| `agents/argus.md`, `agents/qa-tester.md` | Thin-layer + marketplace agent overrides with `readonly: true` |

Everything else under `cursor/.cursor/` and the Cursor marketplace plugins is generated from `.claude/`. End users should install the **Cursor Plugin** (`plugins/daedalus-cursor` via `.cursor-plugin/marketplace.json` or `~/.cursor/plugins/local`); the thin layer is the script-install fallback.
