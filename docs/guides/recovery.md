# Workflow run recovery (Daedalus 0.5.0)

Run state lives under `.workflow/runs/<run-id>/` (gitignored). The journal (`events.jsonl`) is **integrity-checked, not tamper-proof**: a hash chain catches naive edits; it is not a security boundary.

## In plain English

A long `/project-manager` run is like a **job ticket with a checklist**. Progress is saved as you go. If the chat dies mid-way, you **resume the same ticket** instead of starting from zero. A **lease** is just “who is allowed to mark steps done right now,” so two sessions do not fight over the same run. Cancel stops new work; it does not delete your code. Repairing a broken journal is a last resort after you confirm what to keep.

## Everyday commands

| Goal | Command |
|---|---|
| Start | `workflow.py init --plan <plan.md> --json` → keep `lease` |
| Continue after interrupt | `workflow.py resume [run-id] --json` → new/same `lease` |
| Inspect (read-only) | `workflow.py status [run-id] --json` (never prints the token; no heartbeat write) |
| Stop admissions | `workflow.py cancel --lease <token>` (working tree unchanged) |
| Broken journal | `workflow.py repair --lease <token> --truncate-to <seq> --confirm` |

Pass `--lease` on every mutating call. Ownership is the matching token, or a live ancestor `host_pid` when the token was lost. A live foreign lease needs `--force` after you confirm (`DAEDALUS_NONINTERACTIVE=1` → `E_NEEDS_HUMAN`).

## Nine reconciliation scenarios (on `resume`)

1. Crash before any change → attempt failed; step pending; next admit is attempt + 1  
2. Partial implementation, no handoff → `awaiting_human`: `continue` / `discard_partial` / `keep_for_human`  
3. Valid handoff on disk, no `step_finished` → finish completed from the handoff  
4. Crash during testing (changes ⊆ test patterns) → automatic rerun  
5. Crash during review/QA → rerun; open `external_intent` without outcome → ask, never replay  
6. External tree change with no running step → `adopt_baseline` or `abort`  
7. Plan Markdown/JSON diverged or digest changed → sync / invalidate + reopen  
8. Policy digest changed → gate evidence stale; reopen test/review/QA  
9. Plugin / format major change → migrate N-1, else `E_VERSION_*`

## Decisions

`awaiting_human` leaves only through `workflow.py decide <option> --lease …`. Options come from `status --json` → `pending_decision`. For BLOCKED (env), clear the blocker then `decide rerun_blocked`.

## `E_JOURNAL_CHAIN`

A bad middle line or broken chain refuses writes. Truncate with `repair --truncate-to <seq> --confirm` (journaled; original backed up under the run's `backups/`), or abandon the run and start a new one. A torn **last** line is auto-truncated on the next open (`journal_repaired`).

## Crash injection (tests only)

`DAEDALUS_CRASH_AT=<point>` makes the runtime `os._exit(137)` at a named point (`after_event_append`, `before_state_rename`, …). It can only crash the runtime; the journal recovers by design.
