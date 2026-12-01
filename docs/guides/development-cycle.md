# Development cycle

Daedalus runs a compounding loop: **Plan → Code → Review → Manual QA → Plan**. Each phase ends with a written artifact. Modes (ASK / PLAN / AGENT) are defined in `.claude/rules/claude-code.md`. Orchestration command: `/project-manager`. Recovery and leases: [recovery.md](recovery.md).

## In plain English

Shipping a change is treated like a **mini project with checkpoints**, not a single chat that ends when the AI says “done.”

| Stage | Everyday meaning |
|---|---|
| **Ask** | Clarify what “done” means before anyone builds. |
| **Plan** | Write the acceptance checklist and who builds which layer — so the next person (or AI) does not invent scope. |
| **Code** | Build one layer at a time (data → API → UI → infra), then run *your* project’s tests. |
| **Review** | A separate inspector (Argus) looks for problems that hurt users, money, or security — not nitpicks about formatting. |
| **QA** | If there is a screen, open it in a real browser and prove each checklist item with a screenshot. |
| **Rework** | Serious review or QA failures get a new written plan; the loop repeats until the gates pass. |

**“Production ready”** is not a vibe. A checklist of automated gates must all pass (tests green, no serious review findings, UI checks passed when required, evidence still fresh). If the run was interrupted, you can resume it — see [recovery.md](recovery.md).

## Refine, then hand off

Before any command or role, the session **refines** the user ask into a tight brief (objective, scope, constraints) — see `token-policy`. Vague restatements waste context; replies stay short and precise; downstream roles should start from a prompt-shaped brief.

## Phases

```text
ASK (optional) → PLAN → Code → Review → Manual QA → production ready
                         ↑_________________________________|
                         rework plan when Critical or QA FAIL
```

| Phase | Command / role | Artifact | Exit condition |
|---|---|---|---|
| **ASK** | Parent only; no file edits | Clarifying questions | Scope and AC unambiguous |
| **PLAN** | `/feature-plan` or `/apply-ticket` | `docs/plans/<slug>.md` (+ mockup HTML if UI changes and no design) | Another agent can implement without guessing |
| **Code** | `/project-manager` Phase A: `implementer` × layers → `test-runner` | Code, tests, handoffs, test report | Trusted checks run; AC mapped to tests |
| **Review** | Phase B: `/argus --local --working-tree` | `docs/reviews/…` | No Critical (critical/important) findings — or rework |
| **QA** | Phase D: `qa-tester` when UI present | `docs/qa/<slug>-qa-N.md` + screenshots | All UI AC PASS — or FAIL → rework / BLOCKED → user |
| **Done** | `workflow.py complete` | Run store closed | Gates G1–G12 all ok |

After PLAN, run `/clear`, then `/project-manager <plan-path>`, so plan-authoring context does not stack into Code.

## The plan is the contract

A plan must include:

- numbered **acceptance criteria**;
- one **`### Layer: <layer> (<packs>)`** task block per affected layer;
- concrete **File changes**;
- **Manual QA** (route, data, per-AC steps) when there is UI-observable behavior;
- design / mockup reference when the UI changes.

Every later handoff traces work to **qualified** ids `<plan-slug>:AC-n`. Rework plans renumber from AC-1, so bare `AC-1` is ambiguous across revisions.

## `/project-manager` under the hood

The command **delegates**; it does not implement. Runtime state lives under `.workflow/runs/<run-id>/` (gitignored): append-only hash-chained journal, atomic `state.json`, lease token.

| Step | What happens |
|---|---|
| **0 Init** | Read profile / config / commands; validate plan (`artifacts.py check`); `workflow.py init --plan` → lease |
| **A Code** | Per layer: `admit implement:<layer>` → spawn implementer → `finish` with handoff. Then `admit test` → test-runner → `finish` |
| **B Review** | `admit review` → Argus local working-tree → `finish`. Critical tier may also run `/argus-scan` |
| **C Rework** | Critical findings or test fail → write `docs/plans/<slug>-rework-N.md` and loop. Env BLOCKED → ask you → `decide` |
| **D QA** | Skip / N/A if no UI; else `/manual-test` → assemble QA report |
| **Complete** | `workflow.py complete --lease` — **only `ok` means production ready** |

Mutating workflow calls require the lease from `init` or `resume`. Interrupted runs: [recovery.md](recovery.md).

### Layer order

Implementers run in dependency order so contracts flow forward:

1. `data` (migrations, schema)
2. `api` and `worker` (can run as separate spawns)
3. `ui`
4. `infra`

`lib` / `cli` before consumers. Each implementer gets **only its layer section**, prior **contracts**, packs and safe commands — not the entire plan dump.

### Severity in the cycle

| Argus severity | Cycle treatment |
|---|---|
| critical, important | **Critical** → rework plan |
| consider | Suggestion → does not block by itself |

QA **FAIL** → rework. QA **BLOCKED** (auth, server down, missing data) → ask the user; not a code failure.

## Production ready = gates, not prose

`workflow.py complete` re-checks gates (see ARCHITECTURE §5 and `lib/machine.py`). Conceptually:

| Gate | Intent |
|---|---|
| G1 | Required steps finished for the tier (implement + test; +review; +qa if UI; …) |
| G2 | No blocked-env steps left open |
| G3 | No open critical/important review findings |
| G4 | Test report verdict is pass |
| G5 | All qualified AC covered by tests |
| G6–G8 | Review / test / QA evidence fresh; QA not FAIL |
| G9 | No undecided out-of-scope work |
| G10 | Critical tier approved when required |
| G11 | Journal integrity |
| G12 | No unresolved source/digest drift |

Do **not** declare production ready from chat alone.

## Other commands on the same rails

`/scaffold`, `/test-gen`, `/code-cleanup`, `/code-optimize`, `/trace-flow`, `/argus-scan`, `/new-task` all read the same profile and packs and obey the same mode and command-trust rules. They just don't always drive the full lease machine.

## Related

- [Under the hood](under-the-hood.md)
- [Roles](roles.md)
- [Argus and failure modes](argus-and-failure-modes.md)
- [Recovery](recovery.md)
