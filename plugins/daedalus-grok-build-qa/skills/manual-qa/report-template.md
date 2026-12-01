<!-- Layout reference. The report is not written by hand: the tester returns a `daedalus.qa-cases/1` JSON block, `artifacts.py qa-assemble` writes `docs/qa/<slug>-qa-<N>.json` (`daedalus.qa/1`, the verdict computed) and renders this Markdown from it, opening with `<!-- daedalus:json kind=qa sha256=… -->` and closing with `<!-- daedalus:render sha256=… -->`. The JSON sits next to the Markdown, and `artifacts.py check` flags an edited report (E_REPORT_EDITED). AC ids are qualified: `<plan-slug>:AC-n`. -->

# Manual QA: <feature> — run <N>

- **Plan:** `docs/plans/<slug>.md` (+ rework plans in scope)
- **Date (UTC):** <YYYY-MM-DD HH:MM>
- **Commit:** <short sha> (uncommitted changes: yes / no)
- **Base URL / API:** <http://localhost:5173> / <local branch API | staging> (never production)
- **Browser / viewport:** Chrome via Playwright MCP, 1440×900
- **Auth:** role <label> (verified: yes / no) · mode attended / unattended · session warning: none / ending soon (never an email)
- **Design reference:** `docs/plans/mockups/<slug>.html` | <link> | none
- **Verdict:** PASS | FAIL | BLOCKED

## Results

| AC | Case | Verdict | Evidence | Note |
|---|---|---|---|---|
| <plan-slug>:AC-1 | <short name> | PASS | `run-<N>/AC-1-<case>-<state>.png` | |

## Cases

### <plan-slug>:AC-1 — <short case name>

- **Route:** <path>
- **Preconditions / data:** <what had to be true>
- **Steps:** <numbered, as performed>
- **Expected (from AC):** <observable outcome>
- **Actual:** <what the page showed>
- **Evidence:** `run-<N>/<file>.png`
- **Console / network:** <none | errors and failing requests during this case>

## Mockup comparison

| Element (AC) | Mockup | Actual | Result |
|---|---|---|---|

## Rework items

| Severity | AC | Suspected file | Required change | Evidence |
|---|---|---|---|---|

## Blocked

| Case | Blocker | User action needed |
|---|---|---|

## Observations (not graded)

- <AC ambiguities, AC/mockup conflicts, issues outside the changed pages>
