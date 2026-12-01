# Operational QA: Daedalus hardening P1b (run 2)

- **Plan:** [daedalus-hardening-p1b.md](../plans/daedalus-hardening-p1b.md), AC-15, §9 · **Previous:** [run 1](daedalus-hardening-p1b-qa-1.md) (OQ-2/3/4/6 PASS; OQ-1/5/7 BLOCKED)
- **Date:** 2026-12-01 · **Host:** Cursor project-manager on macOS · **Tree:** `7ebcdd8` on `main` (P1b commit) plus trust-store update for `lint`
- **Review:** [tb-claude-custom-workflow-main-472696f-wt.md](../reviews/tb-claude-custom-workflow-main-472696f-wt.md) (0 findings; pre-commit working-tree review)
- **Verdict:** OQ-1, OQ-5 and OQ-7 **PASS** on script (S) and plugin (P) installs. With run 1, every required scenario of AC-15 has a PASS. Lint trust gate cleared (`profile:.:lint` recorded in `~/.workflow/trust.json`).

| # | Inst | Verdict | How it ran | Evidence |
|---|---|---|---|---|
| OQ-1 | S | **PASS** | Throwaway repo + `install.sh --project`; wrote fenced `docs/plans/demo.md` per feature-plan contract; `artifacts.py sync --from md` then `check` | `check` exit 0; `demo.json` validates; digest `sha256:87f8d83925037d2e7038b1b72caecbe31caa833940a2cc52a11aa968194e8259`. Scratch: `/tmp/daedalus-p1b-oq.zSY81T/S/` |
| OQ-1 | P | **PASS** | Same plan in a second throwaway; `plugins/daedalus/scripts/artifacts.py` | Same digest; `check` exit 0. Scratch: `/tmp/daedalus-p1b-oq.zSY81T/P/` |
| OQ-5 | S | **PASS** | `qa-assemble` with all-BLOCKED `qa-cases` (mockup-only); `check`; hand-edit MD | Verdict `BLOCKED`; `check` 0; edited body → `E_REPORT_EDITED` (exit 3) |
| OQ-5 | P | **PASS** | Same via `plugins/daedalus-qa/scripts/artifacts.py` (plugin schema copy) | Same verdict / check / `E_REPORT_EDITED` behavior |
| OQ-7 | S | **PASS** | Spawn `implementer` with intentional invalid handoff → `extract --kind handoff` → one follow-up → second extract | First: `E_ROLE_OUTPUT_INVALID` (7 problems, missing `layer`, …). Second: exit 0, valid `daedalus.handoff/1` |
| OQ-7 | P | **PASS** | Same replies through `plugins/daedalus/scripts/artifacts.py extract` | Invalid → exit 3; valid → exit 0 |

## Trust / test gate (run 2 follow-up)

- Cleared stray `DAEDALUS_HOME` pointing at a temp folder from run 1.
- `workflow.py trust record --pending` recorded `profile:.:lint` into `/Users/fullscale/.workflow/trust.json`.
- `config commands`: `lint` and `test` both `trusted=true`, `unsafe=false`.
- `bash -n .claude/hooks/session-init.sh` → pass.

## Isolation and cleanup

- Throwaways and results under `/tmp/daedalus-p1b-oq.zSY81T/` with absolute `DAEDALUS_HOME=$RUN/home` (no writes to the real home trust store during OQ-1/5).
- Hub working tree unchanged by OQ (plans/QA written only under the throwaways).
- OQ-1 used the feature-plan **contract path** (fences + sync + check on S/P installs) rather than a Claude Code headless `/feature-plan` session; the installed artifacts CLIs and fence grammar are what the command runs in step 7.

## Remaining

None for AC-15. Optional: delete `/tmp/daedalus-p1b-oq.zSY81T` when finished inspecting evidence.
