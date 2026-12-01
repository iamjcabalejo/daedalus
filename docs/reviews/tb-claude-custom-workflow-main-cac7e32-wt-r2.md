## Argus review

Rework AC-1 is met: Critical `cac7e32-1` is fixed (hub prepare path is rewrite-friendly, plugin commands pin `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py`, `refs-02` asserts it). No Critical or important findings remain on the rework scope; only prior Suggestions stay open as consider (explicitly out of this rework).

**Done well:** `test_refs_02_plugin_prepare_path` fails if either plugin `/argus` or `/argus-scan` lacks `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py`.

**Since the last revision:** 1 earlier finding verified fixed, 2 still open.

**1. [consider · ownership] AC-14 says check.yml never calls `test-all.sh`, but it still does**
AC-14 claims CI “lists each hub check by name and never calls `test-all.sh`”. The workflow still runs `scripts/test-all.sh` and only adds a second `test-argus.sh` step (comment admits a later split). The standalone argus gate that fails on a broken detector import is present; the “never calls test-all” claim is not.
- Fix: Either split hub checks into named steps and drop `test-all.sh` from CI, or rewrite AC-14 to match the dual-run design.
- Where: `.github/workflows/check.yml:23-30`; ticket `argus-token-diet:AC-14` (still open from an earlier revision)
- Cost: CI refactor vs doc/AC correction; dual-run is redundant but harmless today.
<!-- argus-finding:cac7e32-2 -->

**2. [consider · correctness] Git-quoted non-ASCII paths unquote to mojibake (AC-4 edge)**
`unquote_git_path` uses `bytes(…).decode("unicode_escape")` without the latin-1→UTF-8 round-trip git octal escapes need. A path like `"a/caf\303\251.py"` becomes wrong, so index `path`, `head_lines`, coverage and uncovered can attach to a non-existent checkout path. ASCII spaces are covered by prepare-08; non-ASCII is not.
- Fix: Decode git C-quotes as `unicode_escape` then `.encode("latin-1").decode("utf-8")` (or equivalent); add a fixture path with octal UTF-8 escapes to prepare-08.
- Where: `.claude/scripts/argus-prepare.py:185-200` (still open from an earlier revision)
- Cost: Few lines + one fixture; low risk if repos stay ASCII-only.
<!-- argus-finding:cac7e32-3 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:cac7e32d2e45e8dd5e9ad579544e90c44101b088 -->

<details><summary>Run notes</summary>

- Config: domain ticketboat; tickets.system none
- Rubric: bundle · packs ci-cd,data-warehouse,go,iac,node-js,python,serverless-queues,web-frontend · domain pack ~/.claude/skills/argus/domains/ticketboat.md · ~15787 tokens
- Findings JSON: [tb-claude-custom-workflow-main-cac7e32-wt-r2.json](tb-claude-custom-workflow-main-cac7e32-wt-r2.json)
- Scope: working-tree · rework verify · not posted

</details>
