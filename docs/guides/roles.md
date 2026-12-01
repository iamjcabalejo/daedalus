# Roles

Roles are the workers. Commands orchestrate; roles do one job with a hard tool boundary and a structured handoff. Source definitions: `.claude/agents/<name>.md`. Plugin installs spawn them as `daedalus:<name>` (QA as `daedalus-qa:qa-tester`).

Related: [development-cycle.md](development-cycle.md), [argus-and-failure-modes.md](argus-and-failure-modes.md), [profile-and-packs.md](profile-and-packs.md).

## In plain English

Imagine a small studio, not one person wearing every hat:

| Role | Everyday job |
|---|---|
| **Implementer** | The **builder**. Gets one floor of the building (database, API, or screen), follows the written plan, and leaves notes for the next floor. Does not redesign the whole house. |
| **Test-runner** | The **lab tech**. Runs the project’s own automated checks and fills gaps in tests. Allowed to touch test files, not rewrite the product for fun. |
| **Argus** | The **independent inspector**. Can look and report; **cannot** change the code. Uses a fixed safety checklist (failure modes). Serious issues stop the line. |
| **QA tester** | The **person clicking the app**. Opens the real pages in Chrome and proves each user-facing promise with a screenshot. Reports pass/fail; does not fix. |
| **Tech-stack researcher** | Optional **advisor** before building: “given this repo, which approach fits?” |
| **Technical writer** | Optional **documenter** when you need guides or traces — not on the main ship path. |

A **command** (like `/project-manager`) is the **foreman**: it hands each worker a short brief, checks their written handoff, and decides what happens next. Workers do not get the whole novel — only their chapter — so they stay focused and safer.

## How a role is driven

1. The parent command resolves the profile and config, then writes a **short brief** (plan path, layer, packs, trusted commands, AC ids — not a dump of the whole plan).
2. It spawns the role with the Agent tool.
3. The role loads only the skills and **pack sections** its job needs.
4. It returns Markdown notes plus a **fenced JSON** block (`daedalus.handoff/1`, `daedalus.test-report/1`, `daedalus.review-findings/1`, or `daedalus.qa-cases/1`).
5. The parent validates that block with `artifacts.py extract`. Invalid output gets **one** follow-up naming the errors; a second invalid reply fails the step.

Tool lists enforce "no edits" for read-only roles. Limits like "test files only" are enforced by the role prompt.

---

## `implementer` — AGENT (Code)

**Job:** implement exactly one layer's tasks from the plan, in the idioms the repo already uses, with tests that prove the acceptance criteria.

**Spawned by:** `/project-manager`, once per affected layer, in order:

`data` → `api` / `worker` → `ui` → `infra`  
(`lib` and `cli` run before whatever consumes them.)

`/code-cleanup` and `/code-optimize` reuse the same approach without always spawning a separate agent.

### What it loads

1. `.workflow/profile.json` (`project-profile` skill)
2. Pack **`## Build`** and **`## Test`** for its roots (or `_generic.md` if none)
3. A skim of **`failure-modes.md`** for families the change touches (partial failure, money, auth, caching, …) — so it builds with the same questions Argus will ask later
4. Neighbouring files, README/CONTRIBUTING, lint config — **repo conventions and `house_rules` win over packs**
5. Overlay rules when the brief names them

### What it receives

| Brief field | Meaning |
|---|---|
| `plan` + layer section | Only its block (for example `### Layer: api (python)`), not the whole plan |
| `layer` / `roots` | Which layer and profile roots it owns |
| `packs` / `commands` | Stack packs and **trusted, non-unsafe** commands |
| `ac` | Qualified ids `<plan-slug>:AC-n` (bare `AC-1` is ambiguous across rework plans) |
| `contracts` | Schemas, endpoints or events earlier layers produced |

### Work loop

1. List files it will touch before editing.
2. Implement in the plan's order (schema → repo → service → handler, or component → page → wiring).
3. Write/update tests next to the code; every AC gets at least one test; bug fixes get a regression that fails without the fix.
4. Run only safe commands from the brief; fix what this change broke; report pre-existing failures.
5. **Stay in layer.** Need a migration for the API while doing UI? Stop and report the dependency — don't edit another layer.

### Handoff

Markdown notes (files changed, AC → tests, commands run, Done / Deferred / Assumptions / Env) plus `daedalus.handoff/1` JSON. The next layer's brief includes `contracts` from this handoff.

**Will not:** expand scope, edit other layers, run unsafe commands, commit, or push.

---

## `test-runner` — AGENT (Code), test step

**Job:** prove the change with the project's own tools; fill AC test gaps; edit **test files only**.

**Spawned by:** `/project-manager` after every implementer for the round finishes.

### What it loads

- Profile: `roots[].commands`, `test.frameworks`, `test.patterns`
- Pack **`## Test`** and **`## Commands`**
- `test-strategy` skill

### Work loop

1. Map every qualified AC to a test; list gaps.
2. Fill gaps in the repo's existing framework and layout. Mock only at edges the pack names.
3. Run checks per touched root when present: `typecheck` → `lint` → `test` → `build` (narrowest first, then full).
4. Separate failures caused by this change from pre-existing ones — without stashing or switching branches.

Returns a Markdown report plus `daedalus.test-report/1` (`verdict`: pass / fail / blocked). Commands skipped as untrusted or unsafe are **BLOCKED (env)**, not a code failure.

---

## `argus` — AGENT (Review), read-only

**Job:** review a PR, a local branch/working-tree diff, or a repo scan. Material findings only, graded critical / important / consider, each with Fix / Where / Cost (and a failure-mode family id).

**Tools:** Read, Grep, Glob, Bash, Skill — **no Edit or Write**.

**Spawned by:** `/argus`, `/argus-scan`, and `/project-manager` Phase B (`/argus --local --working-tree`).

Prefer loading the prepared **`rubric.md` once** (core + failure modes + pack Review sections + domain + house rules + template). Fallback: load those pieces manually if prepare failed.

Deep dive: [argus-and-failure-modes.md](argus-and-failure-modes.md).

Returns the review/scan Markdown body plus `daedalus.review-findings/1`. **Never** posts, creates tickets, or approves — posting is the command's job, and only with `--post`.

---

## `qa-tester` — AGENT (QA), read-only

**Job:** open the exact changed pages in Chrome (Playwright), walk every UI-observable acceptance criterion, compare to the mockup, prove each PASS / FAIL / BLOCKED with a screenshot.

**Spawned by:** `/manual-test` and `/project-manager` Phase D, only when the profile shows `ui.present: true`. Otherwise every AC is **N/A**.

Settings come **in the brief** (base URL, auth, overlay) — the role does not re-read config files. It returns `daedalus.qa-cases/1`; the parent runs `artifacts.py qa-assemble` to write `docs/qa/…` with digests and overall verdict.

Plugin installs use the companion **`daedalus-qa`** plugin so Playwright MCP starts only when UI QA is needed.

---

## Planning helpers

| Role | Mode | Job |
|---|---|---|
| `tech-stack-researcher` | PLAN (no product edits) | Compare options against the detected stack before implementation; optional on `/feature-plan` / `/new-task` |
| `technical-writer` | AGENT | Audience-targeted docs; used by `/new-task` / `/trace-flow` perspectives, not on the main Code → Review → QA path |

---

## Why separate roles instead of one agent

| Problem one agent causes | How roles fix it |
|---|---|
| Implements and "reviews" its own work | Argus has no write tools and a separate rubric |
| Mixes API and UI changes in one context dump | One implementer per layer, briefed only on its block |
| Skips the repo's real test commands | test-runner runs profile commands and edits tests only |
| Declares UI done without clicking | qa-tester is AC-driven with screenshots |
| Burns tokens loading every pack section | Each role loads only Build, Test or Review |

Selection rules and spawn naming: `.claude/skills/agent-selection/SKILL.md`.
