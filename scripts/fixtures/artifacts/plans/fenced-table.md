# Demo profile page

Prose before the fences: this text is free and never part of the plan JSON.

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** standard
- **Security:** none
- **Performance:** critical
<!-- /daedalus:contract:workflow -->

## Acceptance criteria

<!-- daedalus:contract:ac -->
| AC | Criterion | Verification |
|---|---|---|
| **AC-1** | The profile loads.<br>It shows the name. | test_profile |
| **AC-2** | A duplicate name returns 409 (a literal \| pipe). | test_dup |
<!-- /daedalus:contract:ac -->

## Layers

### Layer: api (python)

Notes about the API layer stay as they are.

<!-- daedalus:contract:tasks layer=api roots=. packs=python -->
- [ ] **T1** Add the endpoint
  - files: `app/api.py`, `app/schemas.py`
  - ac: AC-1, AC-2
- [x] **T2** Add the tests
  - depends_on: T1
  - writes: `tests/**`
<!-- /daedalus:contract:tasks -->

### Layer: ui (web-frontend)

<!-- daedalus:contract:tasks layer=ui roots=web packs=web-frontend,ci-cd -->
- [ ] **T3** Add the page
  - files: `web/src/Profile.tsx`
  - ac: AC-1
<!-- /daedalus:contract:tasks -->

## File changes

<!-- daedalus:contract:files -->
**Create**
- `app/api.py` — the endpoint
- `web/src/Profile.tsx`

**Modify**
- `app/schemas.py`

**Delete**
- `app/old.py` — replaced
<!-- /daedalus:contract:files -->

## Manual QA

<!-- daedalus:contract:manual_qa -->
- **Applicable:** yes — the page is new
- **Base URL:** http://localhost:5173

| AC | Route | Steps | Expected | Mockup state |
|---|---|---|---|---|
| AC-1 | /profile | 1. Open it | The name shows | loaded |
| AC-2 | /profile | 1. Save twice | An error shows |  |
<!-- /daedalus:contract:manual_qa -->

<!-- daedalus:contract:tdd_waivers -->
- AC-2: covered by the contract test only
<!-- /daedalus:contract:tdd_waivers -->

Prose after the last fence.
