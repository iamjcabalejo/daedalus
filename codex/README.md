# Generated Codex packaging

Do not edit by hand. Regenerate with `scripts/build-codex.sh`.

Install into a project (never writes `~/.codex`):

```bash
./install.sh --project /path/to/your/repo --codex
```

That copies `AGENTS.md`, `.agents/skills/`, and `.codex/hooks.json` to the project root (alongside `.claude/` from the same install). Details: `docs/guides/codex-adapter.md`.
