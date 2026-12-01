---
name: workflow-artifacts
description: The versioned artifacts the workflow writes and reads (plans, role handoffs, test reports, review and QA records, evidence): their kinds and schemas, the JSON Schema subset, canonical form and digests, plan contract fences, evidence classes and freshness, and the version rules. Use when a command or role produces or checks a plan, a handoff, a test report, a review or a QA record, or runs artifacts.py.
---

# Workflow artifacts

Plans, role outputs and records are JSON with a schema and a version, so a tool can check them instead of trusting prose. The tool is `artifacts.py`; the schemas are in `schemas/` next to this file. Python 3.8+, standard library only.

**Run it as** `python3 -I <artifacts> <command>`, where `<artifacts>` is `${CLAUDE_PLUGIN_ROOT}/scripts/artifacts.py` in a plugin install (the `daedalus-qa` plugin has its own copy plus the schemas in `scripts/schemas/`), otherwise `scripts/artifacts.py` in the `.claude/` folder the command was loaded from. Exit codes: 0 ok, 2 usage, 3 rejected (validation, divergence, stale or edited report), 4 invalid or unreadable input, 5 legacy input (a plan with no fences). Errors print `{code, message, fix}`.

## Kinds

Every artifact has `schema: "daedalus.<kind>/<major>"`.

| Kind | Who writes it | Notes |
|---|---|---|
| `plan`, `task` | `/feature-plan`, `/apply-ticket` (`sync`, `adopt`) | `docs/plans/<slug>.json`, the contract of the fenced plan |
| `handoff` | `implementer` | a claim; AC ids are qualified |
| `test-report` | `test-runner` | a claim; carries `verdict`, `failures[].pre_existing`, `ac_coverage[]` |
| `review-findings` | `argus` | the findings block after the review body |
| `review` | `artifacts.py review-assemble` | the bundle's scope and fingerprint, the claim and the body's digest |
| `qa-cases` | `qa-tester` | cases with a verdict each |
| `qa` | `artifacts.py qa-assemble` | `docs/qa/<slug>-qa-N.json`; the verdict is computed |
| `evidence` | the runtime (`lib/evidence.py`) | see **Evidence** |
| `policy`, `trust` | the config and trust code | their schema files live here |
| `gate`, `waiver`, `escalation`, `capability`, `context` | later phases | **drafts**: they may change until their first writer ships |
| `run-manifest`, `run-state`, `event`, `usage` | `workflow.py` runtime (`lib/runtime.py`) | `.workflow/runs/<id>/`; registered by `runtime.ensure_run_kinds()` |

Benchmark results (`daedalus.bench/1`) keep their schemas in `bench/schema/`.

**Qualified AC ids.** Outside a plan's own JSON, an acceptance criterion is `<plan-slug>:AC-n`, where `<plan-slug>` is the plan file's stem (`user-profile`, `user-profile-rework-1`). A rework plan numbers from AC-1 again, so a bare id is ambiguous. The schema pattern is `^[a-z0-9][a-z0-9.-]*:AC-[0-9]+$`.

## Role blocks

`implementer` returns `daedalus.handoff/1`, `test-runner` `daedalus.test-report/1`, `argus` `daedalus.review-findings/1`, `qa-tester` `daedalus.qa-cases/1`, each as the **last fenced `json` block** of its reply with `schema` set. `artifacts.py extract --kind <kind>` reads a reply on stdin and prints the validated JSON, or exits 3 with the errors. A command that receives a reply sends the role **one** follow-up naming the errors (the same agent, via SendMessage), accepts the second answer, and fails with `E_ROLE_OUTPUT_INVALID` if it's still invalid. `tech-stack-researcher` and `technical-writer` keep prose returns.

A test report's `verdict` follows **fail > blocked > pass**: `fail` when any failure has `pre_existing: false`, else `blocked` when any command is blocked, else `pass`. The same order computes a QA verdict.

## The schema subset

`schemas/*.schema.json` use a documented subset of JSON Schema draft 7; the validator rejects any other keyword **when the schema loads** (`E_SCHEMA_KEYWORD`, with the JSON pointer), so a schema can't look validated and not be.

- **Validating:** `type` (a name or a list; `integer` accepts a float with no fraction, never a boolean), `enum`, `const`, `required`, `properties`, `additionalProperties` (boolean or schema), `items` (one schema), `minItems`, `maxItems`, `minLength` (code points), `pattern` (Python `re.search`, unanchored), `minimum`, `maximum`, and local `$ref` (`#`, `#/definitions/…`, `#/$defs/…`).
- **Annotations (validate nothing):** `$schema`, `$id`, `$comment`, `title`, `description`, `definitions`, `$defs`.
- **Dialect:** `pattern` uses Python's `re`. Stay in the common subset with ECMA-262: no lookbehind, no named groups.

## Canonical form and digests

`canonical_bytes(obj)` is `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)` in UTF-8; `digest(obj)` is `sha256:<hex>` of it. Digested kinds use integers. `artifacts.py digest <file>` prints one. Only Python produces and verifies these digests; a model never copies a digest by hand.

## Rendered reports and records

`render` writes Markdown for `handoff`, `test-report` and `qa`, opening with `<!-- daedalus:json kind=<kind> sha256=<digest> -->` and closing with `<!-- daedalus:render sha256=<digest of the body> -->`. `check <report.md>` reports `E_REPORT_STALE` when the sibling JSON changed and `E_REPORT_EDITED` when the body differs from a fresh render. A review's body stays model-written: `check` on `docs/reviews/<name>.json` verifies that finding ids and severities match the body's finding lines and markers, and that `body_sha256` matches.

## Plan contract fences

Plans carry fenced sections (`workflow`, `ac`, `tasks` per layer, `files`, `manual_qa`, optional `tdd_waivers`), and a sibling `docs/plans/<slug>.json`. The grammar, an example and the authoring steps are in the `feature-planning` skill. The commands:

- `check <plan.md>`: 0 when the fences and the JSON agree; 3 `E_ARTIFACT_DIVERGED` (names the differing sections); 4 invalid; 5 `E_PLAN_LEGACY` (no fences).
- `sync <plan.md> --from md|json`: from Markdown rewrites the JSON (and creates it); from JSON rewrites only the fenced sections. Revalidates, backs up what it replaces, prints `{old_plan_digest, new_plan_digest}`.
- `adopt <plan.md> [--write]`: fences a 0.4.0 plan (a dry run unless `--write`; the original goes to `.workflow/backups/<UTC ts>/`). What it can't map is listed as `E_ADOPT_AMBIGUOUS` with the line, and nothing is written.

Prose outside the fences isn't part of the JSON, so prose edits don't change `plan_digest`. `Tier: trivial` is valid grammar but refused by the runtime until the tier classifier exists (P3).

## Source fingerprint and review scope

`artifacts.py fingerprint [--rev REV]` prints a reproducible digest of the source tree (overall and per root): the files present in the working tree (so a staged and an unstaged deletion agree), mode from `lstat`, symlinks hashed as link text, never followed, and independent of the index. It excludes only `docs/reviews/**`, `docs/qa/**`, `docs/traces/**`, `docs/scans/**` and `.workflow/runs/**`. A clean checkout's working-tree digest equals `--rev HEAD`.

`argus-bundle.sh --local [--working-tree] [base]` prints `SCOPE=head|working-tree` and `FINGERPRINT=sha256:…` and writes `bundle.json`. `head` (the default) diffs `merge-base..HEAD` and warns about uncommitted changes; `working-tree` diffs the merge base against the working tree, untracked non-ignored files included, through a temporary index that never touches the developer's own. The fingerprint is taken before and after the diff, and a change aborts with "tree changed while bundling". A review record carries the scope and the fingerprint of the tree its bundle diffed.

## Evidence

`daedalus.evidence/1` records bind a claim to the tree it describes: the run, step and attempt; the base revision and head SHA; the source fingerprint (overall and per root); the plan, policy, commands, input and test-definition digests where they apply; the Daedalus version; toolchain versions; the result; UTC time; and `enforcement` (`absent` until the command guard ships). Records hold digests, ids, statuses and counts, never source text, prompts or command text.

| Class | Meaning | Set by |
|---|---|---|
| `claim` | a role's JSON, taken at its word | `evidence.write_claim` |
| `local` | produced by the executor on this machine | the executor (a later phase) |
| `ci` | produced by the CI gate's checks job | the gate (a later phase) |
| `human` | a recorded decision; advisory in CI | `evidence.write_human` |

The class comes from the writer function, never from input or configuration. `evidence.write()` creates `evidence/<id>.json` once (`O_EXCL`). **Freshness:** `evidence.freshness(record, current)` lists every digest that differs (per root when the record names roots); a record is fresh only when all of them match. A `legacy: true` record, and a `scope: head` record over a dirty tree, are never fresh.

## Version rules

- A reader accepts the current major **N** and **N-1** (N-1 is validated against its own schema, then upgraded in memory); anything else is refused with `E_SCHEMA_VERSION` and a fix ("written by a newer Daedalus; upgrade it, or finish on the version that wrote it" / "older than N-1; migrate with the Daedalus that wrote it, or start over").
- **Freeze rule:** a kind's major is frozen once a shipped release writes it. Before that its `/1` draft may change (the drafts in the table above).
- `artifacts.py migrate <file> [--dry-run]` moves N-1 to N with a backup under `.workflow/backups/<UTC ts>/` (repository files) or the user folder's `.workflow/backups/` (user files); `backups/` is git-ignored.
- Every persisted format carries a version: the profile (`schema: 1`), config (`version: 1`, optional), the trust store and every artifact (`schema`).

## Do not

- Don't hand-write a digest, fingerprint, verdict or `plan_digest`; run the tool that computes it.
- Don't edit a rendered report: change the JSON and render again, or fix the source and assemble again.
- Don't add keywords outside the subset to a schema.
