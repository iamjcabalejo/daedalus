# Under the hood

Daedalus is not an application runtime. It is a **prompt program** that turns a coding agent into a Plan → Code → Review → QA team, plus a handful of **deterministic scripts** that detect your repo, enforce trust, and assemble review/QA artifacts.

This guide is the mental model. Deeper maps live in [ARCHITECTURE.md](../../ARCHITECTURE.md). Role and Argus detail: [roles.md](roles.md), [argus-and-failure-modes.md](argus-and-failure-modes.md).

## In plain English

Think of Daedalus as a **standard operating procedure** you give an AI — not a second product that runs your website.

- When you open a project, it **looks around** (what languages, where the UI is, how you normally run tests) and writes that down so later steps do not guess.
- When you ask for a feature, it does not jump straight to code. It **writes a plan**, **builds in layers** (database, API, screen, …), **has a separate reviewer** check for real harm, and — if there is a UI — **clicks through the pages** like a careful human QA person.
- Most of the “intelligence” is written as **instructions** (Markdown playbooks). A few **scripts** handle things that must be exact: “what is this repo?”, “is this command safe to run?”, “save this review with a fingerprint.”
- Safety defaults: it will not deploy or wipe a database without asking, reviewers cannot secretly edit code, and nothing is committed or pushed unless you say so.

The rest of this page is the same idea in system terms.

## Three ideas

1. **One source tree, many installs.** Everything is written once under `.claude/` (commands, agents, skills, rules, hooks, scripts). Builds emit the Claude Code plugins, the Cursor thin layer, and what `install.sh` copies. You never edit `plugins/` by hand.
2. **Facts are detected, not configured.** On session start, `detect-stack.py` maps roots, layers, stack packs and commands into `.workflow/profile.json`. Choices (tickets, overlay, house rules, command overrides) live separately in `.workflow/config.yml`.
3. **Prompts are the program; scripts are the guardrails.** Behavior lives in Markdown. Scripts do only what must be deterministic: detection, config/trust resolution, Argus bundles, artifact digests, packaging, CI checks.

## The stack of prompts

```text
You type a slash command
        ↓
Command (orchestrator)     → resolves profile + config, writes a short brief
        ↓
Role (subagent)            → does the work within tool boundaries
        ↓
Skill + pack sections      → knowledge loaded on demand (Build / Test / Review / …)
        ↓
Rules / workflow-contract  → always-on session contract (or loaded as a skill in plugin installs)
```

| Kind | Path | Loads when |
|---|---|---|
| Commands | `.claude/commands/` | You run `/setup`, `/feature-plan`, `/project-manager`, `/argus`, … |
| Roles | `.claude/agents/` | A command spawns `implementer`, `argus`, `qa-tester`, … |
| Skills | `.claude/skills/` | A role or command loads them by name (`stacks`, `argus-rubric`, `project-profile`, …) |
| Rules | `.claude/rules/` | Every session in a script install; plugin installs get the same text via `workflow-contract` |
| Hooks | `.claude/hooks/` | Session start (detect + summarize), Bash audit |
| Scripts | `.claude/scripts/` | Called by hooks and commands (`detect-stack.py`, `workflow.py`, `argus-bundle.sh`, …) |

A role never loads the whole knowledge base. The **implementer** reads pack `## Build` and `## Test`; **Argus** reads `## Review` (usually already baked into one `rubric.md`); **test-runner** reads `## Test` and `## Commands`. That keeps context small and stack-specific.

## What happens in a target project

When you open a repo that has Daedalus installed (plugin or `.claude/` copy):

1. **SessionStart** runs `session-init.sh` → `detect-stack.py --ensure`. If `.workflow/profile.json` is missing or stale (manifest or pack-rule digest changed), it is refreshed within a hard time budget. The hook never fails the session.
2. You run a command. It calls `workflow.py config resolve` and `config commands` so it knows facts, choices, and which commands are `trusted` and not `unsafe`.
3. For a feature, you plan (`/feature-plan` or `/apply-ticket`), clear context, then `/project-manager <plan>` drives Code → Review → QA through leases and gates. See [development-cycle.md](development-cycle.md).

Artifacts land in the **target** project, not in the hub:

| Phase | Artifact |
|---|---|
| Plan | `docs/plans/<slug>.md` (+ mockup HTML when UI changes and no design exists) |
| Review | `docs/reviews/…` (+ sibling JSON from `review-assemble`) |
| QA | `docs/qa/<slug>-qa-N.md` (+ screenshots) |
| Scan | `docs/scans/…` |

## Hub vs target

| | This repository (hub) | A project using Daedalus |
|---|---|---|
| Holds | Prompts, packs, detector, Argus rubric, build/install | Application code |
| `.workflow/` | Gitignored locally | Usually committed so the team shares one profile |
| Roles run against | The hub itself when you develop Daedalus | Your app's roots and packs |

## Safety in one paragraph

Roles may run only commands that `workflow.py config commands --json` reports as `trusted: true` and `unsafe: false`. Deploy/migrate/publish-style commands stay `unsafe` even if a committed profile claims otherwise. Review and QA roles have no write tools. Nothing is committed or pushed unless you ask. Details: [trust-and-policy.md](trust-and-policy.md).

## Where to go next

- [Development cycle](development-cycle.md) — phases, handoffs, G1–G12 gates
- [Roles](roles.md) — implementer, test-runner, Argus, QA
- [Argus and failure modes](argus-and-failure-modes.md) — how reviews actually check a diff
- [Profile and packs](profile-and-packs.md) — detection and stack knowledge
- [ARCHITECTURE.md](../../ARCHITECTURE.md) — packaging, config chain, decisions D1–D27
