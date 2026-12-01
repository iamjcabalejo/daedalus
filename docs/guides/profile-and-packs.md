# Profile and packs

How Daedalus learns a repository, and how stack knowledge reaches each role without hard-coding a language into prompts.

Related: [under-the-hood.md](under-the-hood.md), [adding-a-stack.md](adding-a-stack.md), [trust-and-policy.md](trust-and-policy.md), [ARCHITECTURE.md §4](../../ARCHITECTURE.md#4-project-profile-and-configuration).

## In plain English

Before anyone builds, Daedalus **reads the project like a new teammate on day one**:

| Idea | Everyday meaning |
|---|---|
| **Profile** | A **fact sheet**: what folders are apps, which languages they use, whether there is a UI, and which test/lint commands the repo already declares. Detected automatically — not a long setup form. |
| **Config** | Your **preferences**: ticket system, team overlay, house rules, review tweaks. Choices you make, separate from facts. |
| **Packs** | Short **playbooks per technology** (Python, React, Terraform, …). The builder opens the “how to build/test” chapters; the inspector opens the “how reviews fail here” chapter. |
| **No pack?** | It still works with a generic playbook and the 19 failure-mode questions, and the review says which files had no specialist guide. |
| **Command trust** | The AI may only run checks that are **known safe for this repo** (or that you explicitly trusted). Deploy / migrate / destroy stay behind a human “are you sure?” |

So prompts never say “assume FastAPI.” They say “open the packs listed on the fact sheet.” That is how one plugin serves many stacks.

## Two files, two jobs

| File | Holds | Who writes it |
|---|---|---|
| `.workflow/profile.json` | **Facts:** roots, layers, packs, commands, UI flags, integrations, gaps | `detect-stack.py` (session hook or `/setup`) |
| `.workflow/config.yml` | **Choices:** overlay, tickets, chat, graph, ignore, house rules, command overrides, QA, review | You or `/setup` for choices you confirm |

Target repos usually **commit** both so the team shares one picture. The hub gitignores its own `.workflow/`.

Never hand-edit `profile.json`. Use `/setup`, or `detect-stack.py --set` / `--confirm` as `/setup` does.

## Detection pipeline (brief)

`detect-stack.py` is read-only against the project (files + `git` reads; no network, no project code execution):

1. **Walk** the tree with depth, file-count and time caps; skip vendor/build/cache.
2. **Find roots** from manifests (`package.json`, `pyproject.toml`, `go.mod`, `*.csproj`, …) and workspace layouts.
3. **Describe each root:** languages, frameworks, **packs** (from pack frontmatter `detect:`), merged **commands** (scripts, Make/Task, conventions, CI lines).
4. **Pick a layer** (first match): `ui` → `api` → `worker` → `data` → `cli` → `infra` → `lib`. Layer drives plan blocks and implementer order.
5. **Integrations:** code host from `git remote`, ticket key pattern from recent commits, Graphify when `graphify-out/graph.json` exists.
6. **Gaps:** missing test command, language without a pack, UI without a dev URL, early stop — shown in `/setup` and the session summary.

Freshness: `manifest_hash` and `rules_digest` (detector + pack frontmatter). Stale → refresh on next `--ensure`. Carry-over keeps user-set commands across regenerations when roots are stable.

SessionStart runs detection with a soft/hard time budget so the hook never blocks a session; a partial profile records a gap to run `/setup --refresh`.

## Stack packs

Packs live in `.claude/skills/stacks/<name>.md`. Each has frontmatter for detection and **five sections** so roles load only what they need:

| Section | Consumed by |
|---|---|
| `## Build` | `implementer` |
| `## Test` | `implementer`, `test-runner` |
| `## Review` | Argus (usually via assembled `rubric.md`) |
| `## Commands` | `/setup`, `test-runner` |
| `## Entry points (scan mode)` | `/argus-scan` |

Detection uses:

- **`files`** — strong globs (`**/*.py`, `go.mod`);
- **`signals`** — tokens in manifests (imports, package names);
- **`weak`** — shared extensions that only extend a pack that already matched.

No pack → `_generic.md` + [failure modes](argus-and-failure-modes.md); Argus names uncovered files. Multiple packs can apply (for example `python` + `serverless-queues`); more specific wins conflicts; **repo `house_rules` override packs**.

Authoring: [adding-a-stack.md](adding-a-stack.md). Template: `.claude/skills/stacks/_template.md`.

## How knowledge flows into a brief

```text
detect-stack.py  →  profile.json (packs, commands, layer)
                            ↓
workflow.py config commands  →  trusted / unsafe flags
                            ↓
/project-manager brief       →  layer + packs + safe commands + AC
                            ↓
implementer loads stacks/<pack>.md ## Build + ## Test
argus-prepare loads         ## Review into rubric.md
```

Prompts never hard-code "this is a FastAPI repo". They say "read the packs listed in the brief."

## Command trust (why the agent asks)

A command in the profile is not automatically runnable. Effective trust comes from `workflow.py config commands --json`:

- **`trusted: true` and `unsafe: false`** → roles may run without asking.
- **Untrusted** (inferred, or committed override / user command without trust-store digest) → ask or `/setup`.
- **`unsafe: true`** (deploy, migrate, publish, destroy, … by name **or** script body) → never auto-run, even if marked trusted.

Trust digests live in `~/.workflow/trust.json` (outside the repo). Changing command text invalidates trust. Full story: [trust-and-policy.md](trust-and-policy.md).

## Configuration chain (one line)

`workflow.py config resolve` merges organization → user → workspace → repository → per-run `--set` with preference vs security merge rules. Commands and hooks must not combine YAML files themselves. Levels and key classes: ARCHITECTURE §4.4 and the trust guide.

## Overlays

Private team folders (gitignored under `overlays/<name>/` except `_template/`) add:

- always-on context for the session hook;
- Argus **domain** packs (business invariants);
- ticket / chat defaults;
- QA sign-in notes;
- daily-report sources.

They never ship inside the public plugin build. Guide: [writing-an-overlay.md](writing-an-overlay.md).

## Optional code graph

When the profile shows Graphify (or config sets `graph: graphify`), orientation uses `graphify query` / `path` / `explain` per phase budget. Without a graph, roles use narrow search. The core workflow never requires you to build a graph.

## Related scripts

| Script | Role |
|---|---|
| `detect-stack.py` | Facts → `profile.json` |
| `validate-profile.py` | Schema check |
| `workflow.py` | `config resolve\|commands`, trust, run machine (`init` / `admit` / `finish` / `complete`) |
| `artifacts.py` | Plan/review/QA digests, extract handoff kinds, assemble |
