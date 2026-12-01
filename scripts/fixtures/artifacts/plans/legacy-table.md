# Legacy table plan

- **Type:** Infrastructure (workflow hub): a thing
- **Metadata:** `Security: critical`

## 2. Acceptance criteria

| AC | Criterion | Verification |
|---|---|---|
| **AC-1** | First criterion.<br>Second line. | U-1 |
| **AC-2** | Uses a \| pipe. | U-2 |

## 4. Layer tasks

### Layer: lib (python, ci-cd)

- **Root(s):** `.`
- **Needs:** nothing.

**Tasks**
- [ ] **T1 Skeleton:** `lib/version.py` and stubs (AC-1).
- [x] **Second thing:** with no id, covers AC-2 and AC-9.
- [ ] **T3 Third:** has a nested list
  - `a`: one
  - `b`: two

## 6. File changes (root `.`)

**Create**
- `lib/{schema,artifacts}.py` — the library
- `scripts/test.sh`

**Modify**
- `lib/old.py`

**Delete**
- `lib/dead.py`

**Not touched:** `bench/**`

## 9. Manual QA

Base URL: `http://localhost:5173`

| AC | Route | Steps | Expected result | Mockup state |
|---|---|---|---|---|
| AC-1 | /x | open | shows | none |
| AC-2 | /y | open | shows |  |
