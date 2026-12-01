# Guides

How Daedalus works, and how to extend it. For the full component map, packaging, trust levels and design decisions, see [ARCHITECTURE.md](../../ARCHITECTURE.md).

## In plain English

Daedalus is a **playbook for an AI coding assistant**. Instead of one agent guessing and shipping, it runs a small team with fixed jobs: write a plan, build one piece at a time, check the work against known ways software breaks, then click through the product in a real browser. Every step leaves a document you can read. You do not need to configure a language stack — it looks at your project and adapts.

Each under-the-hood guide below starts with a **In plain English** section, then the technical detail.

## Under the hood

Start here if you want to understand the plugin as a system:

| Guide | In plain English | What it explains |
|---|---|---|
| [Under the hood](under-the-hood.md) | What Daedalus *is* (a playbook + safety rails, not a new app server) | Mental model: prompts, profile, packs |
| [Development cycle](development-cycle.md) | Plan → build → inspect → click-test, with a written paper trail | Phases, handoffs, “production ready” |
| [Roles](roles.md) | Who does what on that team (builder, tester, inspector, QA) | Implementer, test-runner, Argus, qa-tester |
| [Argus and failure modes](argus-and-failure-modes.md) | Why a separate inspector uses a 19-item safety checklist | FM catalog, gate, review pipeline |
| [Profile and packs](profile-and-packs.md) | How it “learns” your project and which playbooks to open | Detection, packs, command trust |

## Operator and maintainer

These also open with **In plain English** where it helps.

| Guide | When you need it |
|---|---|
| [Trust and policy](trust-and-policy.md) | Why a command won't run, trust store, unsafe vocabulary, config levels |
| [Recovery](recovery.md) | Interrupted `/project-manager` runs, leases, resume, journal repair |
| [Adding a stack](adding-a-stack.md) | Author a new pack under `.claude/skills/stacks/` |
| [Writing an overlay](writing-an-overlay.md) | Team-specific domain packs, tickets, QA auth, chat |
| [Migrating from the original install](migrating-from-the-original-install.md) | Fixed Ticketboat roles → Daedalus roles and packs |
| [Grok Build](grok-build.md) | Formerly Cursor: plugin paths, Agents Window vs Terminal UI rules |
| [Codex adapter](codex-adapter.md) | Packaging (`AGENTS.md`, skills, hooks); enforcement probe-gated |
| [Benchmarks](benchmarks.md) | Hub `bench/` probes (not shipped in the plugin) |
