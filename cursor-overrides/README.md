# Cursor overrides (hand-authored)

Snippets fed into `scripts/build-cursor.sh`. Edit these; regenerate `cursor/.cursor/` (never hand-edit the generated tree).

| Path | Becomes |
|---|---|
| `workflow-contract.mdc` | `cursor/.cursor/rules/workflow/workflow-contract.mdc` |
| `mcp.json` | `cursor/.cursor/mcp.json` (Playwright for QA) |
| `hooks.json` | `cursor/.cursor/hooks.json` (fallback `sessionStart` when Claude-settings import is off) |
| `agents/argus.md`, `agents/qa-tester.md` | `cursor/.cursor/agents/…` with `readonly: true` (overrides the generated copies) |

Everything else under `cursor/.cursor/` is generated from `.claude/` (all other agents, workflow rules, stack-pack rules, command skills).
