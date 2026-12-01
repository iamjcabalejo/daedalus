<!-- daedalus:json kind=qa sha256=sha256:c3b786e8209d9fbd4c3519a62efbb29ced4ccad0a81ade7dbf65707fea1f9312 -->
# Manual QA: demo — run 2

- **Plan:** `docs/plans/demo.md`
- **Date (UTC):** 2026-12-01 10:05
- **Commit:** abc1234 (uncommitted changes: yes)
- **Base URL / API:** mockup
- **Auth:** mode none
- **Design reference:** `docs/plans/mockups/demo.html`
- **Source fingerprint:** `sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`
- **Verdict:** FAIL

## Results

| AC | Case | Verdict | Evidence | Note |
|---|---|---|---|---|
| demo:AC-1 | opens | PASS | `run-2/AC-1-open.png` |  |
| demo:AC-2 | saves \| twice | FAIL | `run-2/AC-2.png` | console error |

## Cases

### demo:AC-1 — opens

- **Route:** /x
- **Steps:**
  1. Open /x
  2. Click save
- **Expected (from AC):** it opens
- **Actual:** it opened
- **Evidence:** `run-2/AC-1-open.png`
- **Console / network:** none

### demo:AC-2 — saves | twice

- **Route:** /x
- **Expected (from AC):** 409 shows
- **Actual:** nothing &lt;!-- shown --&gt;
- **Evidence:** `run-2/AC-2.png`
- **Console / network:** none

## Mockup comparison

| Element (AC) | Mockup | Actual | Result |
|---|---|---|---|
| header (AC-1) | blue | blue | match |

## Rework items

| Severity | AC | Suspected file | Required change | Evidence |
|---|---|---|---|---|
| Critical | demo:AC-2 | — | Expected: 409 shows — actual: nothing &lt;!-- shown --&gt; | run-2/AC-2.png |

## Blocked

| Case | Blocker | User action needed |
|---|---|---|
| login | no session | run --login |

## Observations (not graded)

- AC-2 is ambiguous
<!-- daedalus:render sha256=sha256:122fb09c4d94f97da310963a404f24241c21f7cdf8069bcf04c1453b1b0c64cd -->
