# Legacy bullets plan

- **Type:** Feature

## Acceptance criteria

- **AC-1 First thing.** Given a bundle, it works.
  - nested detail
- **AC-2 — Second thing.** It also works.

## Technical design

Some prose.

### Layer: api (python)

- **Roots:** `.`

- [ ] Implement the endpoint (AC-1)
- [ ] Wire it up

### Layer: ui (web-frontend)

- **Root(s):** `web`, `admin`

- [ ] Build the page

## File changes

- **Add:** `src/new.py` (new module)
- **Modify:** `src/app.py`, `src/util.py`
- **Delete:** `src/gone.py`

## Manual QA

N/A: no UI-observable AC. Operational checks run elsewhere.
