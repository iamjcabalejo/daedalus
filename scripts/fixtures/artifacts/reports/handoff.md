<!-- daedalus:json kind=handoff sha256=sha256:5f8a63184f716c6bd490a4e3ec23f46c35115ef425fc83d9f8526ab1d9a1b91c -->
# Implementer handoff — Layer: lib (python, ci-cd)

- **Status:** partial

## Files changed

- `lib/a.py` — new module
- `lib/b.py`

## Acceptance criteria

- **Done:** demo:AC-1
- **Deferred:** demo:AC-2

### AC covered by tests

- demo:AC-1 → `tests/test_a.py::test_ok`
- demo:AC-2 → no test named

## Commands run

- `pytest -q` → pass — 12 passed
- `ruff check .` → fail

## Contracts produced

- GET /x -> 200

## Deferred

- AC-2 waits for the api layer

## Env and config

- none
<!-- daedalus:render sha256=sha256:04ba42cb9e932311796ba84cce5e3648926de75c5751d9574a47f624e02dcd6b -->
