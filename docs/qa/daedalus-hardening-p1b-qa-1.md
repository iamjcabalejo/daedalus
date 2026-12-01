# Operational QA: Daedalus hardening P1b (run 1)

- **Plan:** [daedalus-hardening-p1b.md](../plans/daedalus-hardening-p1b.md), AC-15, §9
- **Date:** 2026-12-01 · **Host:** Cursor project-manager on macOS · **Tree:** uncommitted working tree on `main` over `472696f` (P1a merged)
- **Review:** [tb-claude-custom-workflow-main-472696f-wt.md](../reviews/tb-claude-custom-workflow-main-472696f-wt.md) (`scope: working-tree`, 0 findings)
- **Verdict:** Scriptable OQ-2, OQ-3, OQ-4 and OQ-6 **PASS**. OQ-1, OQ-5 and OQ-7 **BLOCKED** (need headless Claude Code / interactive maintainer on script and plugin installs). AC-15 is **not closed** until those three clear on S and P.

| # | Mode | Verdict | Evidence |
|---|---|---|---|
| OQ-1 | Headless S+P `/feature-plan demo` | **BLOCKED** | Needs Claude Code headless (`DAEDALUS_NONINTERACTIVE=1`) in throwaway S and P installs; not run in this Cursor project-manager session |
| OQ-2 | Script: edit fenced AC → `check` → `sync --from md` | **PASS** | Adopted a copy of `daedalus-hardening-p1a.md`; after AC edit, `check` exited 3 with `E_ARTIFACT_DIVERGED` naming `ac`; `sync --from md` printed digests `sha256:4b96…dab0fe` → `sha256:4382…321061d`; re-`check` exited 0 |
| OQ-3 | `/argus --local --working-tree` | **PASS** | Bundle `SCOPE=working-tree`, `FINGERPRINT=sha256:99b463eb7b2ab8e7cccd0070cc32b9da49d0f2afe5fe3fa149510d38d64a6e4f`; assembled review JSON matches; unit suite already proves developer index untouched (`U-bundle-worktree-03`) |
| OQ-4 | `/argus --local` (head) | **PASS** | Bundle `SCOPE=head`, `FINGERPRINT=sha256:94135d46a8ac22ce71073aa4799b9bcfc5db1b6e6f43ca9473fa3bb60792dc22` — differs from the working-tree fingerprint above; dirty-tree path still uses head scope |
| OQ-5 | `/manual-test` → BLOCKED cases → QA JSON | **BLOCKED** | Needs `/manual-test` (or `/daedalus-qa:manual-test`) against the mockup server on S and P so `qa-assemble` runs end-to-end |
| OQ-6 | `artifacts.py adopt` dry-run then `--write` | **PASS** | Dry-run: `adopted: true`, `wrote: false`. `--write`: fences + `adopt-sample.json`, backup under `.workflow/backups/<UTC>/` (gitignored); `check` exited 0. Temp sample removed after the run |
| OQ-7 | Interactive invalid handoff follow-up | **BLOCKED** | Maintainer: spawn `implementer` with a brief that forces a missing handoff field; confirm one follow-up then accept or `E_ROLE_OUTPUT_INVALID` |

## Isolation and cleanup

- OQ-2/OQ-6 used `docs/plans/_oq_tmp/` (removed) and `.workflow/backups/` entries (removed after the run; path is gitignored).
- No writes to the maintainer's real `~/.workflow` in these script checks (`DAEDALUS_HOME` pointed at a temp absolute path where used).
- Hub `.workflow/profile.json` unchanged.

## Remaining maintainer steps

1. Run OQ-1, OQ-5 and OQ-7 on **script** and **plugin** installs per plan §9; append or write `docs/qa/daedalus-hardening-p1b-qa-2.md`.
2. Trust the profile `lint` command with `/setup` (or confirm it) so the project-manager test gate is not BLOCKED (env) on `bash -n .claude/hooks/session-init.sh`.
