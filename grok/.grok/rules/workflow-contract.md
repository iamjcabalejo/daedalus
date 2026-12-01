# Workflow contract (Grok Build)

# Workflow contract (Grok Build)

Grok Build (formerly Cursor) already imports `.claude/agents/` and `.claude/skills/` when that tree is present. This thin layer adds always-on rules, slash-command skills, readonly Argus/QA overrides, and Playwright MCP. Scripts live under `.claude/scripts/`. Paths stay under `.cursor/` (official Grok Build plugin layout).

## Before planning or coding

1. **Read `.workflow/profile.json`**, or run `python3 -I .claude/scripts/detect-stack.py --stdout` (read-only). The session-start hook is fire-and-forget in Grok Build — do not assume its summary arrived.
2. **Resolve config and commands** with `python3 -I .claude/scripts/workflow.py config resolve --json` and `… config commands --json`. Run only commands reported `trusted: true` and `unsafe: false`; ask before any other, or run `/setup`.
3. **Load pack sections** for the roots you touch (Build / Test / Review) from `.claude/skills/stacks/`, or `_generic.md` when none match.

## Cycle and modes

- Refine the request into a tight brief, then hand off (`token-policy`).
- Plan → Code → Review/Test → Manual QA → Plan (`compounding-dev-cycle`).
- Modes (`claude-code`): ASK (no edits) → PLAN (`docs/plans/**` only) → AGENT Code (`implementer` per layer, then `test-runner`) → AGENT Review (`/argus --local`) → AGENT QA (`qa-tester` when a UI is present).
- After `/feature-plan` or `/apply-ticket`, clear context, then `/project-manager <plan-path>`.
- Do not commit, push, or open a pull request unless the user explicitly asks.

## Invoking work in Grok Build

- Slash commands are skills under `.cursor/skills/<name>/` (`/setup`, `/feature-plan`, …). Use the text typed after the command as arguments (no `$ARGUMENTS`).
- Delegate to subagents by name; all roles live under `.cursor/agents/` (`implementer`, `test-runner`, `argus`, `qa-tester`, `tech-stack-researcher`, `technical-writer`). `argus` and `qa-tester` are `readonly: true`.
- Playwright for browser QA is declared in `.cursor/mcp.json`.
- Terminal UI dual-surface rules (always-apply only) live under `.grok/rules/*.md` when installed with `--cursor` / `--grok`. See `docs/guides/grok-build.md`.
