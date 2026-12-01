## Argus review

Token-diet Code (prepare, skill split, role/commands, usage, hub tests) matches AC-1–5 and AC-13; AC-14 is incomplete on plugin path rewrite and CI shape, and AC-9–12 stay deferred. Main open risk: plugin `/argus` may not run the shipped `argus-prepare.py`. Not reviewed: out-of-focus trees (`plugins/daedalus-cursor/**`, `cursor/.cursor/**`, bulk regenerated plugins) and lightly skimmed focus fixtures/plugin byte mirrors.

**Done well:** `argus-prepare.py` reuses `detect-stack.py` matchers and is locked by prepare-01…12 plus usage canary fixtures in `scripts/test-argus.sh`.

**1. [important · ownership] Plugin `/argus` never pins prepare to `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py` (AC-14)**
AC-14 requires build-plugin to rewrite the prepare invocation to `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py`. Hub and plugin commands still say `python3 -I <scripts>/argus-prepare.py` and list `$HOME/.claude/scripts/` first. `build-plugin` only rewrites literal `.claude/scripts/…` paths, so this stays unresolved. A plugin session that resolves `<scripts>` to a stale or missing home install fails prepare and falls back to manual rubric load, undoing the token diet while CI still looks green.
- Fix: In `.claude/commands/argus.md` and `argus-scan.md`, invoke `.claude/scripts/argus-prepare.py` (so rewrite emits `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py`), prefer plugin root over `$HOME` in plugin installs; add a refs/build check that the plugin command contains that path; re-run `build-plugin.sh`.
- Where: `.claude/commands/argus.md:52-54`; `plugins/daedalus/commands/argus.md:52-54`; `plugins/daedalus/commands/argus-scan.md:46`
- Cost: Small prompt edit + regenerate plugin; no runtime API change.
<!-- argus-finding:cac7e32-1 -->

**2. [consider · ownership] AC-14 says check.yml never calls `test-all.sh`, but it still does**
AC-14 claims CI “lists each hub check by name and never calls `test-all.sh`”. The workflow still runs `scripts/test-all.sh` and only adds a second `test-argus.sh` step (comment admits a later split). The standalone argus gate that fails on a broken detector import is present; the “never calls test-all” claim is not.
- Fix: Either split hub checks into named steps and drop `test-all.sh` from CI, or rewrite AC-14 to match the dual-run design.
- Where: `.github/workflows/check.yml:23-30`; ticket `argus-token-diet:AC-14`
- Cost: CI refactor vs doc/AC correction; dual-run is redundant but harmless today.
<!-- argus-finding:cac7e32-2 -->

**3. [consider · correctness] Git-quoted non-ASCII paths unquote to mojibake (AC-4 edge)**
`unquote_git_path` uses `bytes(…).decode("unicode_escape")` without the latin-1→UTF-8 round-trip git octal escapes need. A path like `"a/caf\303\251.py"` becomes wrong, so index `path`, `head_lines`, coverage and uncovered can attach to a non-existent checkout path. ASCII spaces are covered by prepare-08; non-ASCII is not.
- Fix: Decode git C-quotes as `unicode_escape` then `.encode("latin-1").decode("utf-8")` (or equivalent); add a fixture path with octal UTF-8 escapes to prepare-08.
- Where: `.claude/scripts/argus-prepare.py:185-200`
- Cost: Few lines + one fixture; low risk if repos stay ASCII-only.
<!-- argus-finding:cac7e32-3 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:cac7e32d2e45e8dd5e9ad579544e90c44101b088 -->

<details><summary>Run notes</summary>

- Config: domain ticketboat from overlay/user config; tickets.system none from default
- Rubric: bundle · packs ci-cd,data-warehouse,go,iac,node-js,python,serverless-queues,web-frontend · domain pack ~/.claude/skills/argus/domains/ticketboat.md · ~15767 tokens
- Findings JSON: [tb-claude-custom-workflow-main-cac7e32-wt.json](tb-claude-custom-workflow-main-cac7e32-wt.json)
- Scope: working-tree · DIFF_LINES=41211 (focus-prioritized) · not posted

</details>
