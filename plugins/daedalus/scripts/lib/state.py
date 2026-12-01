"""Run store, flock and lease (daedalus-hardening-p1c §3.2–3.3).

Every mutating call: flock → verify journal → check lease → evaluate → append event → atomic state.json →
heartbeat → unlock. The lease token proves ownership; host_pid is a staleness hint and second proof.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

from . import artifacts, gitutil, journal
from .version import DAEDALUS_VERSION

RUNS_DIR = Path(".workflow") / "runs"
LOCK_NAME = "run.lock"
MANIFEST_NAME = "manifest.json"
STATE_NAME = "state.json"
USAGE_NAME = "usage.json"
HOST_NAMES = frozenset({"claude", "claude.exe"})

E_RUN_ACTIVE = "E_RUN_ACTIVE"
E_RUN_AMBIGUOUS = "E_RUN_AMBIGUOUS"
E_RUN_LEASE_LIVE = "E_RUN_LEASE_LIVE"
E_RUN_NOT_FOUND = "E_RUN_NOT_FOUND"
E_RUN_TERMINAL = "E_RUN_TERMINAL"
E_NEEDS_HUMAN = "E_NEEDS_HUMAN"

TERMINAL = frozenset({"ready", "cancelled"})


class StateError(Exception):
    """Run-store / lease error with a stable code."""

    def __init__(self, code: str, message: str, fix: str, exit_code: int = 3,
                 extra: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.fix = fix
        self.exit_code = exit_code
        self.extra = extra or {}

    def as_dict(self) -> Dict[str, Any]:
        out = {"code": self.code, "message": self.message, "fix": self.fix}
        out.update(self.extra)
        return out


def _utc_iso(now: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))


def _file_stamp(now: Optional[float] = None) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() if now is None else now))


def _parse_iso(value: str) -> float:
    return time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone


def _fsync_dir(folder: Path) -> None:
    try:
        descriptor = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        if hasattr(fcntl, "F_FULLFSYNC"):
            try:
                fcntl.fcntl(descriptor, fcntl.F_FULLFSYNC)
                return
            except OSError:
                pass
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def atomic_write_json(path: Path, obj: Any, *, crash_before_rename: str = "",
                      crash_after_rename: str = "") -> None:
    """Write JSON atomically: temp → fsync → rename → dir fsync (AC-1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = artifacts._json_text(obj) if hasattr(artifacts, "_json_text") else (
        json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(str(tmp), flags, 0o644)
    try:
        data = text.encode("utf-8")
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    if crash_before_rename:
        journal.crash_maybe(crash_before_rename)
    os.replace(str(tmp), str(path))
    if crash_after_rename:
        journal.crash_maybe(crash_after_rename)
    _fsync_dir(path.parent)


def runs_root(repo: Union[str, Path]) -> Path:
    return Path(repo) / RUNS_DIR


def list_runs(repo: Union[str, Path]) -> List[Path]:
    root = runs_root(repo)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / MANIFEST_NAME).is_file())


def load_manifest(run_dir: Path) -> Dict[str, Any]:
    return artifacts.load(run_dir / MANIFEST_NAME, "run-manifest")


def load_state(run_dir: Path) -> Dict[str, Any]:
    return artifacts.load(run_dir / STATE_NAME, "run-state")


def is_terminal(state: Dict[str, Any]) -> bool:
    return state.get("phase") in TERMINAL


def non_terminal_runs(repo: Union[str, Path]) -> List[Tuple[Path, Dict[str, Any], Dict[str, Any]]]:
    found: List[Tuple[Path, Dict[str, Any], Dict[str, Any]]] = []
    for run_dir in list_runs(repo):
        try:
            manifest = load_manifest(run_dir)
            state = load_state(run_dir)
        except (artifacts.ArtifactError, OSError, json.JSONDecodeError):
            continue
        if not is_terminal(state):
            found.append((run_dir, manifest, state))
    return found


def discover_run(repo: Union[str, Path], run_id: Optional[str] = None) -> Path:
    """Resolve a run directory: explicit id, or the single non-terminal run."""
    root = runs_root(repo)
    if run_id:
        path = root / run_id
        if not (path / MANIFEST_NAME).is_file():
            raise StateError(E_RUN_NOT_FOUND, f"run {run_id!r} was not found under {root}",
                             "pass a valid --run id from `workflow.py status`, or init a new run")
        return path
    active = non_terminal_runs(repo)
    if not active:
        raise StateError(E_RUN_NOT_FOUND, "no non-terminal run exists",
                         "run `workflow.py init --plan <plan.md>` first")
    if len(active) > 1:
        ids = [p.name for p, _, _ in active]
        raise StateError(E_RUN_AMBIGUOUS, f"multiple non-terminal runs: {', '.join(ids)}",
                         "pass --run <id>", extra={"runs": ids})
    return active[0][0]


def new_run_id(slug: str, now: Optional[float] = None) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-._" else "-" for ch in slug.lower())[:48].strip("-") or "run"
    return f"{_file_stamp(now)}-{safe}"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_ppid_comm(pid: int) -> Tuple[Optional[int], Optional[str]]:
    try:
        import subprocess
        done = subprocess.run(
            ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    if done.returncode != 0 or not done.stdout.strip():
        return None, None
    parts = done.stdout.strip().split(None, 1)
    if not parts:
        return None, None
    try:
        ppid = int(parts[0])
    except ValueError:
        return None, None
    comm = parts[1].strip() if len(parts) > 1 else None
    if comm:
        comm = os.path.basename(comm)
    return ppid, comm


def find_host_pid(start_pid: Optional[int] = None, max_levels: int = 12) -> Optional[int]:
    """Walk this process and its parents for a host CLI executable name (`claude`)."""
    import subprocess
    pid = os.getpid() if start_pid is None else start_pid
    for _ in range(max_levels):
        try:
            done = subprocess.run(
                ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0 or not done.stdout.strip():
            return None
        parts = done.stdout.strip().split(None, 1)
        try:
            ppid = int(parts[0])
        except (ValueError, IndexError):
            return None
        comm = os.path.basename(parts[1].strip()) if len(parts) > 1 else ""
        if comm.lower() in HOST_NAMES:
            return pid
        if ppid <= 1 or ppid == pid:
            return None
        pid = ppid
    return None


def _new_lease_token() -> str:
    """Return a urlsafe token that argparse accepts after `--lease` (no leading '-')."""
    # token_urlsafe uses base64url (A-Za-z0-9_-); ~1.5% of draws start with '-', which
    # argparse then treats as a new flag (`--lease: expected one argument`).
    while True:
        token = secrets.token_urlsafe(24)
        if not token.startswith("-"):
            return token


def make_lease(token: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Any]:
    stamp = _utc_iso(now)
    return {
        "token": token or _new_lease_token(),
        "host": socket.gethostname(),
        "host_pid": find_host_pid(),
        "started": stamp,
        "heartbeat": stamp,
    }


def lease_is_own(lease: Dict[str, Any], token: Optional[str], caller_pid: Optional[int] = None) -> bool:
    """Own with matching token, or with a live ancestor host_pid (AC-1 / a663546-17)."""
    if token and token == lease.get("token"):
        return True
    host_pid = lease.get("host_pid")
    if host_pid is None:
        return False
    if lease.get("host") != socket.gethostname():
        return False
    if not _pid_alive(int(host_pid)):
        return False
    # Second proof: host_pid is an ancestor of the caller.
    pid = os.getpid() if caller_pid is None else caller_pid
    for _ in range(16):
        if pid == int(host_pid):
            return True
        ppid, _comm = _read_ppid_comm(pid)
        if ppid is None or ppid <= 1 or ppid == pid:
            break
        pid = ppid
    return False


def lease_is_stale(lease: Dict[str, Any], ttl_minutes: int, now: Optional[float] = None) -> bool:
    """Stale rules per §3.3 (review a663546-15): live host_pid wins over heartbeat age."""
    now_ts = time.time() if now is None else now
    host_pid = lease.get("host_pid")
    same_host = lease.get("host") == socket.gethostname()
    if host_pid is not None and same_host:
        return not _pid_alive(int(host_pid))
    heartbeat = lease.get("heartbeat") or lease.get("started")
    if not heartbeat:
        return True
    age = now_ts - _parse_iso(str(heartbeat))
    return age > ttl_minutes * 60


def assert_lease(manifest: Dict[str, Any], token: Optional[str], ttl_minutes: int, *,
                 force: bool = False, allow_stale_takeover: bool = True,
                 noninteractive: bool = False) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Return (possibly updated lease, lease_taken data or None). Raises on foreign live lease."""
    lease = dict(manifest.get("lease") or {})
    if lease_is_own(lease, token):
        return lease, None
    stale = lease_is_stale(lease, ttl_minutes)
    if not stale and not force:
        raise StateError(
            E_RUN_LEASE_LIVE,
            "another session holds a live lease on this run",
            "pass --lease <token> from init/resume, wait for the owner, or --force after confirming",
        )
    if force and not stale and noninteractive:
        raise StateError(
            E_NEEDS_HUMAN,
            "taking a live lease needs interactive confirmation",
            "confirm with the user, then retry with --force, or set DAEDALUS_NONINTERACTIVE unset",
            extra={"pending_decision": {
                "kind": "take_lease",
                "options": ["force", "abort"],
                "resume_to": None,
                "message": "another session may still hold this run",
            }},
        )
    if not allow_stale_takeover and stale and not force:
        raise StateError(E_RUN_LEASE_LIVE, "the lease is stale; resume to take it over",
                         "run `workflow.py resume` (or pass --force)")
    reason = "force" if force and not stale else "stale"
    new_lease = make_lease()
    taken = {"reason": reason, "host": new_lease["host"], "host_pid": new_lease["host_pid"]}
    return new_lease, taken


class RunLock:
    """Exclusive flock on run.lock for the critical section."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.path = run_dir / LOCK_NAME
        self._fd: Optional[int] = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_bytes(b"")
        self._fd = os.open(str(self.path), os.O_RDWR)
        fcntl.flock(self._fd, fcntl.LOCK_EX)

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    def __enter__(self) -> "RunLock":
        self.acquire()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.release()


@contextmanager
def locked_run(run_dir: Path) -> Iterator[RunLock]:
    lock = RunLock(run_dir)
    lock.acquire()
    try:
        yield lock
    finally:
        lock.release()


def ensure_runs_ignored(repo: Union[str, Path]) -> List[str]:
    """Idempotently add `runs/` to `.workflow/.gitignore`."""
    return gitutil.ensure_ignored(repo, ["runs/"])


def create_run_dirs(run_dir: Path) -> None:
    for name in ("handoffs", "evidence", "checkpoints", "artifacts", "backups"):
        (run_dir / name).mkdir(parents=True, exist_ok=True)
    (run_dir / LOCK_NAME).write_bytes(b"")


def initial_usage(run_id: str) -> Dict[str, Any]:
    return {
        "schema": "daedalus.usage/1",
        "run_id": run_id,
        "attempts": 0,
        "rounds": 0,
        "tool_calls": 0,
        "by_step": {},
    }


def initial_state(run_id: str, tier: str, layers: List[str], ui_required: bool = False) -> Dict[str, Any]:
    steps: Dict[str, Any] = {}
    for layer in layers:
        sid = f"implement:{layer}"
        steps[sid] = _empty_step(sid)
    for sid in ("test", "review", "scan", "qa", "approve"):
        steps[sid] = _empty_step(sid)
    return {
        "schema": "daedalus.run-state/1",
        "run_id": run_id,
        "seq": 0,
        "phase": "planned",
        "tier": tier,
        "steps": steps,
        "round": 0,
        "pending_decision": None,
        "last_post_fingerprint": None,
        "return_to": None,
        "blocked": [],
        "out_of_scope_pending": [],
        "ac_deferred": [],
        "layers": list(layers),
        "ui_required": ui_required,
        "evidence_ids": [],
        "invalidated_evidence": [],
        "external_intents": [],
    }


def _empty_step(step_id: str) -> Dict[str, Any]:
    return {
        "step_id": step_id,
        "status": "pending",
        "attempt": 0,
        "role": None,
        "agent_id": None,
        "agent_type": None,
        "round": 0,
        "block_reason": None,
        "fail_reason": None,
        "checkpoint": None,
        "handoff": None,
        "evidence_id": None,
        "input_fingerprint": None,
        "write_scope": [],
        "changed_count": None,
        "out_of_scope_count": None,
        "opened_at": None,
        "runnable": [],
        "untrusted": [],
    }


def refresh_heartbeat(manifest: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    lease = dict(manifest.get("lease") or {})
    lease["heartbeat"] = _utc_iso(now)
    out = dict(manifest)
    out["lease"] = lease
    return out


def write_manifest(run_dir: Path, manifest: Dict[str, Any], *, heartbeat: bool = True) -> Dict[str, Any]:
    doc = refresh_heartbeat(manifest) if heartbeat else dict(manifest)
    artifacts.validate_obj(doc, "run-manifest", 1)
    atomic_write_json(run_dir / MANIFEST_NAME, doc)
    return doc


def write_state(run_dir: Path, state: Dict[str, Any], *,
                crash_before_rename: str = "before_state_rename",
                crash_after_rename: str = "after_state_rename") -> None:
    artifacts.validate_obj(state, "run-state", 1)
    atomic_write_json(run_dir / STATE_NAME, state,
                      crash_before_rename=crash_before_rename,
                      crash_after_rename=crash_after_rename)


def write_usage(run_dir: Path, usage: Dict[str, Any]) -> None:
    artifacts.validate_obj(usage, "usage", 1)
    atomic_write_json(run_dir / USAGE_NAME, usage)


def public_manifest(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Manifest view without the lease token (for status)."""
    out = dict(manifest)
    lease = dict(out.get("lease") or {})
    lease.pop("token", None)
    out["lease"] = lease
    return out
