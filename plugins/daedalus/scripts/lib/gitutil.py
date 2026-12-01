"""Git helpers: `git` with GIT_OPTIONAL_LOCKS=0, `-c core.quotepath=off`, `-z` parsing and timeouts
(daedalus-hardening-p1b plan §3.1, §3.11). Python 3.8+, stdlib only.

Nothing here writes the index or refs; `run` is the only place that starts `git`. `GIT_DIR`, `GIT_WORK_TREE` and
`GIT_INDEX_FILE` are inherited on purpose (the Argus bundle sets `GIT_INDEX_FILE` for its temporary index); callers
that must ignore them pass `clean_env=True`.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

DEFAULT_TIMEOUT = 120
IGNORE_FILE = Path(".workflow") / ".gitignore"


class GitError(Exception):
    """A git command failed (non-zero exit, timeout or git missing); `.stderr` has git's message."""

    def __init__(self, message: str, stderr: str = "", code: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        self.stderr = stderr
        self.code = code


def _env(clean: bool) -> Dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    if clean:
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            env.pop(name, None)
    return env


def run(repo: Union[str, Path], *args: str) -> bytes:
    """Run `git -c core.quotepath=off <args>` in `repo` and return stdout bytes (the frozen plan 3.11 form). Raises
    GitError on a non-zero exit, a timeout, or a missing git; `run_ex` takes stdin, a timeout and `clean_env`."""
    return run_ex(repo, *args)


def run_ex(repo: Union[str, Path], *args: str, input_bytes: Optional[bytes] = None, timeout: int = DEFAULT_TIMEOUT,
           clean_env: bool = False, check: bool = True) -> bytes:
    """`run` with options: `input_bytes` for stdin, `timeout` in seconds, `clean_env` to drop GIT_DIR, GIT_WORK_TREE
    and GIT_INDEX_FILE, and `check=False` to return stdout whatever the exit status."""
    command = ["git", "-c", "core.quotepath=off", *args]
    try:
        done = subprocess.run(command, cwd=str(repo), input=input_bytes, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=_env(clean_env), timeout=timeout)
    except subprocess.TimeoutExpired as err:
        raise GitError(f"git {' '.join(args[:2])} timed out after {timeout}s") from err
    except OSError as err:
        raise GitError(f"cannot run git: {err.strerror or err}") from err
    if check and done.returncode != 0:
        stderr = done.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"git {' '.join(args[:2])} failed ({done.returncode}): {stderr[:300]}", stderr, done.returncode)
    return done.stdout


def toplevel(path: Union[str, Path]) -> Path:
    """The real path of the repository's top level containing `path`."""
    start = Path(os.path.realpath(str(path)))
    folder = start if start.is_dir() else start.parent
    out = run(folder, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
    return Path(os.path.realpath(out))


def split_z(data: bytes) -> List[bytes]:
    """The non-empty NUL-separated fields of `-z` output."""
    return [part for part in data.split(b"\0") if part]


def ensure_ignored(repo: Union[str, Path], entries: Iterable[str]) -> List[str]:
    """Append the missing lines to `<repo>/.workflow/.gitignore`, idempotently; return the lines added."""
    target = Path(repo) / IGNORE_FILE
    existing: List[str] = []
    ends_with_newline = True
    if target.is_file():
        text = target.read_text(encoding="utf-8")
        existing = text.splitlines()
        ends_with_newline = text.endswith("\n") or not text
    have = {line.strip() for line in existing}
    added: List[str] = []
    for entry in entries:
        line = entry.strip()
        if line and line not in have and line not in added:
            added.append(line)
    if not added:
        return []
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(str(target), "a", encoding="utf-8") as handle:
        if not ends_with_newline:
            handle.write("\n")
        handle.write("".join(line + "\n" for line in added))
    return added
