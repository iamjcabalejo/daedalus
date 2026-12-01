<!-- daedalus:json kind=test-report sha256=sha256:776631f04a94f5eaf923253ef96ae48019c08f00b2dcc9f3ac242404a6df2449 -->
# Test report

- **Verdict:** fail

## Root `.`

| Command | Status | Exit | Summary |
|---|---|---|---|
| test | fail | 1 | 1 failed \| 11 passed |
| lint | pass | 0 |  |
| typecheck | skipped |  |  |

## Failures

| Id | Command | Pre-existing | Evidence |
|---|---|---|---|
| tests/test_a.py::test_x | test | no |  |
| tests/test_old.py::test_y | test | yes | fails on main |

## AC coverage

| AC | Status | Tests |
|---|---|---|
| demo:AC-1 | covered | tests/test_a.py::test_ok |
| demo:AC-2 | uncovered |  |

## Tests written

- `tests/test_a.py`
<!-- daedalus:render sha256=sha256:9073396c24d012065ed50e2353276ac87a78e9783d388e36baea2da7e9e7b5e2 -->
