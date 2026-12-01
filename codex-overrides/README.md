# Codex overrides (hand-authored)

Snippets fed into `scripts/build-codex.sh`. Edit these; regenerate `codex/` (never hand-edit the generated tree).

| File | Becomes |
|---|---|
| `hooks.json` | `codex/.codex/hooks.json` (project hooks; require Codex project trust) |

Everything else under `codex/` is generated from `.claude/` and `CLAUDE.md`. Install with `./install.sh --project <repo> --codex`. Never writes `~/.codex`.

Enforcement limits: [docs/guides/codex-adapter.md](../docs/guides/codex-adapter.md).
