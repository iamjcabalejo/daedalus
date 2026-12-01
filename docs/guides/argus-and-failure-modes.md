# Argus and failure modes

Argus is the independent reviewer: read-only, stack-agnostic, calibrated on real production reviews. This guide explains **why** it exists, what the **19 failure modes** are for, how **stack packs** specialize them, and what runs **under the hood** when you invoke `/argus` or `/project-manager` hits Phase B.

Canonical procedure: `.claude/skills/argus-rubric/SKILL.md`. Reference tables: [ARCHITECTURE.md §6](../../ARCHITECTURE.md#6-argus-review-and-scan). Catalog source: `.claude/skills/stacks/failure-modes.md`.

## In plain English

Think of the **implementer** as the builder who wants to finish the job. **Argus** is the **independent safety inspector**. The builder is too close to the work to be the only person who signs off. The inspector has **no tools to rewrite the building** — only a clipboard to mark what is wrong.

| Idea | Everyday meaning |
|---|---|
| **Why a separate reviewer?** | People (and AIs) who build something naturally defend it. A second role that cannot edit the code reduces that bias. |
| **Failure modes (19)** | A shared **checklist of ways software often hurts people**: charging twice, losing a batch of work, leaking a password, showing stale data, tests that look green but prove nothing, and so on. Not “rename this variable” or “add more comments.” |
| **Why use that checklist?** | So every change — in any language — gets the **same serious questions**. Technology-specific notes only say *how* those problems usually look in Python, React, Terraform, etc. |
| **Materiality gate** | The inspector keeps only issues with a clear story (“if X happens, Y goes wrong”), a place in the code, and a concrete fix. Vague taste comments are thrown out. |
| **Critical / important / consider** | **Must fix before ship** vs **should fix under normal use** vs **worth knowing, does not block by itself**. In the full workflow, critical and important force a written rework plan. |
| **What runs under the hood** | Gather exactly what changed → attach the checklist and stack notes into one brief → inspector reads and reports → save a review document (and only post to GitHub if you asked). |

**Bottom line:** Failure modes are *what* to watch for. Packs are *how that looks in your stack*. The materiality gate is *whether it is worth filing*. Argus is the role that applies all three without being able to quietly “fix” the code itself.

## Why Argus exists

Coding agents that implement a change are biased toward approving it. Argus is a **separate role** with:

- no Edit/Write tools;
- a fixed rubric (materiality gate + severity by outcome);
- a universal catalog of bug **families**, not style nits;
- pack-specific **signals** so "how does this fail in Python / React / Terraform?" is concrete;
- structured output the parent validates before saving.

In `/project-manager`, findings graded **critical** or **important** map to cycle **Critical** and force a rework plan. **consider** findings are Suggestions and do not block production ready by themselves.

## Modes

| Mode | Trigger | Input | Output |
|---|---|---|---|
| `pr` | `/argus owner/repo#N` | One PR at one head SHA | `docs/reviews/…` — posted only with `--post` |
| `local` | `/argus --local` (PM uses `--working-tree`) | Branch or working-tree diff vs merge-base | Same review body; never posted |
| `scan` | `/argus-scan <repo> [paths]` | Whole repo or paths | `docs/scans/…` — tickets only after you confirm |

## What failure modes are

**In plain English:** nineteen recurring “how this usually goes wrong” stories, written as questions. They travel with every stack so Python and Terraform still answer “can money move twice?” and “will anyone notice if this fails silently?” Style and formatting are out of scope unless they cause a real wrong outcome.

**Failure modes (FM-01…FM-19)** are universal bug **families**: each is a question every diff should be asked, in any language. They are **not** a linter rule set and **not** a checklist of style.

Each family in `failure-modes.md` has:

| Field | Purpose |
|---|---|
| **Ask** | The question to put to the change |
| **Look for** | Concrete signals in code |
| **Grade** | Outcome-based severity hints (critical / important / consider) |
| **Fix** | Usual shapes of a fix |

Examples of the questions:

- FM-01 — Can one bad item fail or replay the whole batch?
- FM-03 — Can a charge or delete happen twice, or stop halfway?
- FM-07 — What breaks with two workers at once?
- FM-13 — Is every permission enforced where the client can't bypass it?
- FM-18 — Do the tests actually prove the claimed behavior?

Full Ask table: [ARCHITECTURE.md §6.4](../../ARCHITECTURE.md#64-failure-mode-families) and the README "What Argus checks" section.

### Why a catalog instead of "look for bugs"?

1. **Coverage without stack lock-in.** New languages don't need a new reviewer persona — they need a short pack that maps how each family shows up.
2. **Shared vocabulary.** Implementers skim the same catalog so they avoid the bugs Argus will flag. Findings carry `family: FM-NN` in JSON for aggregation and pack suggestions.
3. **Calibration.** Severity and the materiality gate were tuned against a real review corpus (`docs/research/`). Rough mix: ~2% critical, ~48% important, ~50% consider; ~39% of reviews are clean.
4. **Noise control.** Style, naming and "add more tests" are out of scope unless they meet the gate (FM-18 flags **false** confidence, never mere absence of tests).

### How packs use failure modes

A stack pack's **`## Review`** section does two things:

1. **`### How the failure modes show up`** — only the FM families that have **stack-specific signals** (for example, FastAPI dependency injection for FM-13, SQS visibility timeout for FM-06).
2. **`### Stack-only checks`** — anything no family covers for that stack.

When no pack matches a changed file, Argus uses `failure-modes.md` + `_generic.md`, lists the file under **not covered by a stack pack**, and may emit `pack_suggestions` (seed for [adding a stack](adding-a-stack.md)).

Domain packs (overlays) and `house_rules` **add** checks; they never lower the materiality gate.

### Categories

Each finding gets one category. Families map roughly as:

| Category | Main families |
|---|---|
| correctness | FM-02, FM-03, FM-09, FM-11, FM-17, FM-18 |
| security | FM-13, FM-14 |
| reliability | FM-01, FM-04–FM-08, FM-10, FM-12, FM-15 |
| performance / cost | FM-05, FM-06, FM-16 |
| architecture / pattern_fit / ownership | FM-10, FM-13, FM-19 |

## The materiality gate

**In plain English:** “Would a real user, real money, or a real approver be worse off?” If the answer is only “I would have named it differently,” it does not make the report.

A candidate finding is kept only if **all** of these hold:

1. **Scenario** — a concrete input, state or sequence leads to a wrong outcome (wrong data, lost write, exploit, outage, misleading approval, real cost). "Could be cleaner" fails.
2. **Location** — `path:line` (or PR description / ticket for ownership).
3. **Fix** — smallest change that closes it.
4. **Not style** — no naming, formatting, import order, or generic "add tests".
5. **Not a duplicate** — one finding per root cause.
6. **"Verify" alone** — confirm-X with no failing scenario in the diff is `consider` at most.

Then severity is graded **by outcome**, not by technology. Always-critical outcomes (live credential, double-grant rate limiter, mixed-currency totals, …) are listed in the rubric and ARCHITECTURE §6.3.

## Pipeline under the hood

**In plain English:** (1) freeze exactly what is being reviewed, (2) attach the ticket/checklist and the right stack notes, (3) let the inspector work from that packet, (4) check the report shape, (5) save it — post online only if you asked.

```text
workflow.py config resolve
        ↓
argus-bundle.sh     → pr.json, diff.patch, checkout, ticket keys, prior/replies, fingerprint
        ↓
ticket-adapters     → ticket.md (or plan AC when project-manager runs the review)
        ↓
argus-prepare.py    → rubric.md + diff/NNNN.patch + diff-index.tsv
        ↓
spawn argus role    → reads rubric once; scoped hunk reads; applies FMs + gate
        ↓
validate body + daedalus.review-findings/1
        ↓
save docs/reviews/*.md  +  artifacts.py review-assemble → *.json
        ↓
optional --post / --compare; then bundle cleanup
```

### Bundle (`argus-bundle.sh`)

Collects a frozen view of what is being reviewed: metadata, unified diff, a checkout at the head SHA, earlier Argus bodies (`prior.md`), author replies since last review. `/project-manager` uses **`--local --working-tree`**: merge-base against the working tree (including untracked non-ignored files) via a temporary index so the developer's index is untouched. Fingerprint is checked before and after; drift aborts the bundle.

### Prepare (`argus-prepare.py`)

Assembles **one** `rubric.md` so the reviewer does not re-open the skill, failure-modes file, every pack, domain and template. Pack selection (reviews):

- profile packs for roots that contain a changed file, **union**
- packs whose `detect.files` match a changed path or root manifest, **or** whose `detect.signals` appear in added diff lines
- `detect.weak` alone never selects a pack
- config `stacks:` replaces auto-detection; `extra_stacks` adds

It reuses `detect-stack.py`'s matchers — no second detection language.

### Reviewer procedure (pr / local)

1. Ticket → numbered AC list; grade each met / not met / not visible.
2. Extract behavioral claims from PR description / plan.
3. Read `diff-index.tsv`, then only needed per-file patches; ±40 lines around hunks; whole file only when small or a contract changed.
4. Ask each relevant FM question using pack signals, domain and house rules.
5. Follow **sibling paths** (create/update/delete, legacy vs new shapes, every provider variant).
6. Weigh tests as evidence (praise real proofs; flag FM-18 false confidence).
7. Reconcile prior finding ids (verified / answered / still open — never re-raise under a new title).
8. Apply materiality gate and severity; write the body from the template.

Soft tool budget: aim ≤30 turns (≤45 when the diff is large); unread files are disclosed in the verdict.

### Scan mode differences

Walk pack **Entry points (scan mode)** (or generic routes/consumers/jobs/CLI), then IaC/CI/config. Scan families (`secrets.*`, `injection.*`, `authz.*`, …) have an **evidence bar** — for example injection needs a path from untrusted source to a string-built sink. Findings are only critical/high. See ARCHITECTURE §6.5.

## What you get as a reader

Each finding in the Markdown review:

- title stating the **consequence**;
- short scenario paragraph;
- **Fix**, **Where**, **Cost**;
- HTML comment marker `<!-- argus-finding:… -->` for stable ids across re-reviews.

The sibling JSON (`daedalus.review/1`) holds stacks, uncovered paths, AC tallies, and each finding's severity, category, family and location — assembled by scripts so the model never invents digests.

## Related

- [Roles — Argus section](roles.md#argus--agent-review-read-only)
- [Adding a stack](adding-a-stack.md) — author Review mappings
- [Writing an overlay](writing-an-overlay.md) — domain packs
- [Trust and policy](trust-and-policy.md) — config that selects stacks / house_rules / ignore
