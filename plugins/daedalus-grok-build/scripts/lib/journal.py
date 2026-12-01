"""Execution journal: append-only, hash-chained events.jsonl (daedalus-hardening-p1c §3.4).

Write order: append + fsync the event line, then the caller updates state.json. Crash injection via
`DAEDALUS_CRASH_AT` (tests only). Integrity-checked, not tamper-proof.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from . import artifacts, schema as schemalib

EVENTS_NAME = "events.jsonl"
SCHEMA_ID = "daedalus.event/1"
GENESIS_PREFIX = b"daedalus.journal/1\n"
FORBIDDEN_DATA_KEYS = frozenset({
    "command", "prompt", "text", "body", "ticket", "source", "content", "message_text",
    "cmd", "stdout", "stderr", "diff",
})

E_JOURNAL_CHAIN = "E_JOURNAL_CHAIN"
E_JOURNAL_PRIVACY = "E_JOURNAL_PRIVACY"
E_JOURNAL_DATA = "E_JOURNAL_DATA"

Reducer = Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]


class JournalError(Exception):
    """Journal integrity or privacy failure (`{code, message, fix}`)."""

    def __init__(self, code: str, message: str, fix: str, exit_code: int = 4) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.fix = fix
        self.exit_code = exit_code

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "fix": self.fix}


def _utc_iso(now: Optional[float] = None) -> str:
    stamp = time.gmtime(time.time() if now is None else now)
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp)


def _file_stamp(now: Optional[float] = None) -> str:
    stamp = time.gmtime(time.time() if now is None else now)
    return time.strftime("%Y%m%dT%H%M%SZ", stamp)


def genesis_digest(run_id: str) -> str:
    """`prev_digest` of event 1 = sha256 of genesis prefix + run_id."""
    return "sha256:" + hashlib.sha256(GENESIS_PREFIX + run_id.encode("utf-8")).hexdigest()


def line_digest(line: bytes) -> str:
    """SHA-256 of one journal line's bytes (without requiring a trailing newline)."""
    return "sha256:" + hashlib.sha256(line).hexdigest()


def crash_maybe(point: str) -> None:
    """Exit 137 when `DAEDALUS_CRASH_AT` equals `point` (recovery tests)."""
    if os.environ.get("DAEDALUS_CRASH_AT") == point:
        os._exit(137)


def _schema_doc() -> Dict[str, Any]:
    path = artifacts.schema_dir() / "event.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


def validate_event_data(event_type: str, data: Any) -> None:
    """Validate `data` against the per-type definition; reject forbidden free-text keys (AC-12)."""
    if not isinstance(data, dict):
        raise JournalError(E_JOURNAL_DATA, f"event data for {event_type} must be an object",
                           "pass only ids, codes, digests, counts and repo-relative paths")
    bad = sorted(FORBIDDEN_DATA_KEYS.intersection(data))
    if bad:
        raise JournalError(E_JOURNAL_PRIVACY,
                           f"event data carries forbidden free-text field(s): {', '.join(bad)}",
                           "store paths and counts only; put command text outside the journal")
    doc = _schema_doc()
    definitions = doc.get("definitions") or {}
    typed = definitions.get(event_type)
    if not isinstance(typed, dict):
        return
    # Validate against the definition object itself (local $refs resolved via the parent document).
    wrapper = {
        "type": "object",
        "additionalProperties": typed.get("additionalProperties", False),
        "required": typed.get("required") or [],
        "properties": typed.get("properties") or {},
        "definitions": definitions,
    }
    errors = schemalib.validate(data, wrapper)
    if errors:
        raise JournalError(E_JOURNAL_DATA,
                           f"event data for {event_type} is invalid: {errors[0].message}",
                           "use only the typed fields for this event type")

def build_event(
    *,
    run_id: str,
    seq: int,
    event_type: str,
    data: Dict[str, Any],
    prev_digest: str,
    step_id: Optional[str] = None,
    attempt: Optional[int] = None,
    role: Optional[str] = None,
    agent_id: Optional[str] = None,
    evidence_refs: Optional[List[str]] = None,
    idempotency_key: Optional[str] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Build and schema-validate one event object (does not append)."""
    validate_event_data(event_type, data)
    event: Dict[str, Any] = {
        "schema": SCHEMA_ID,
        "event_id": f"evt-{seq}-{hashlib.sha256(f'{run_id}:{seq}'.encode()).hexdigest()[:8]}",
        "seq": seq,
        "ts": _utc_iso(now),
        "run_id": run_id,
        "step_id": step_id,
        "attempt": attempt,
        "role": role,
        "type": event_type,
        "data": data,
        "evidence_refs": list(evidence_refs or []),
        "prev_digest": prev_digest,
    }
    if agent_id is not None:
        event["agent_id"] = agent_id
    if idempotency_key is not None:
        event["idempotency_key"] = idempotency_key
    artifacts.validate_obj(event, "event", 1)
    return event


def event_line(event: Dict[str, Any]) -> bytes:
    """Canonical JSON bytes for one journal line (no trailing newline)."""
    return artifacts.canonical_bytes(event)


class Journal:
    """An `events.jsonl` file: verify, append, repair, replay."""

    def __init__(self, path: Union[str, Path], run_id: str) -> None:
        self.path = Path(path)
        self.run_id = run_id
        self._events: List[Dict[str, Any]] = []
        self._lines: List[bytes] = []

    @property
    def events(self) -> List[Dict[str, Any]]:
        return list(self._events)

    @property
    def last_seq(self) -> int:
        return self._events[-1]["seq"] if self._events else 0

    @property
    def last_line_digest(self) -> str:
        if not self._lines:
            return genesis_digest(self.run_id)
        return line_digest(self._lines[-1])

    def open_and_verify(self, *, repair_torn: bool = True) -> Optional[Dict[str, Any]]:
        """Load and verify the chain. Optionally truncate a torn last line and return a repair event payload."""
        if not self.path.exists():
            self._events = []
            self._lines = []
            return None
        raw = self.path.read_bytes()
        repaired: Optional[Dict[str, Any]] = None
        if raw and not raw.endswith(b"\n"):
            if not repair_torn:
                raise JournalError(E_JOURNAL_CHAIN, f"{self.path} ends without a newline (torn write)",
                                   "run workflow.py repair, or resume to auto-truncate the torn last line")
            torn_copy = self.path.with_name(f"{self.path.name}.torn-{_file_stamp()}")
            torn_copy.write_bytes(raw)
            # Keep complete lines only.
            cut = raw.rfind(b"\n")
            kept = raw[: cut + 1] if cut >= 0 else b""
            bytes_truncated = len(raw) - len(kept)
            self.path.write_bytes(kept)
            self._fsync_file()
            repaired = {"bytes_truncated": bytes_truncated, "torn_path": torn_copy.name}
            raw = kept
        lines = [ln for ln in raw.split(b"\n") if ln]
        events: List[Dict[str, Any]] = []
        parsed_lines: List[bytes] = []
        expected_prev = genesis_digest(self.run_id)
        for index, line in enumerate(lines):
            try:
                obj = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as err:
                if index == len(lines) - 1 and repair_torn:
                    # Treat as torn even with a newline (invalid JSON last line).
                    return self._repair_invalid_tail(raw, line, index, str(err))
                raise JournalError(
                    E_JOURNAL_CHAIN,
                    f"{self.path} line {index + 1} is not valid JSON",
                    "run `workflow.py repair --truncate-to <seq> --confirm` or abandon the run",
                ) from err
            if not isinstance(obj, dict):
                raise JournalError(E_JOURNAL_CHAIN, f"{self.path} line {index + 1} is not an object",
                                   "repair or abandon the run")
            seq = obj.get("seq")
            if seq != index + 1:
                raise JournalError(
                    E_JOURNAL_CHAIN,
                    f"{self.path} expected seq {index + 1}, found {seq!r}",
                    "run `workflow.py repair --truncate-to <seq> --confirm` or abandon the run",
                )
            if obj.get("prev_digest") != expected_prev:
                raise JournalError(
                    E_JOURNAL_CHAIN,
                    f"{self.path} chain break at seq {seq}",
                    "run `workflow.py repair --truncate-to <seq> --confirm` or abandon the run",
                )
            if obj.get("run_id") != self.run_id:
                raise JournalError(E_JOURNAL_CHAIN, f"{self.path} seq {seq} has the wrong run_id",
                                   "abandon the run; the journal belongs to another run")
            try:
                artifacts.validate_obj(obj, "event", 1)
                validate_event_data(str(obj.get("type")), obj.get("data") or {})
            except (artifacts.ArtifactError, JournalError) as err:
                raise JournalError(E_JOURNAL_CHAIN, f"{self.path} seq {seq}: {getattr(err, 'message', err)}",
                                   "repair or abandon the run") from err
            events.append(obj)
            parsed_lines.append(line)
            expected_prev = line_digest(line)
        self._events = events
        self._lines = parsed_lines
        return repaired

    def _repair_invalid_tail(self, raw: bytes, bad_line: bytes, index: int, why: str) -> Dict[str, Any]:
        torn_copy = self.path.with_name(f"{self.path.name}.torn-{_file_stamp()}")
        torn_copy.write_bytes(raw)
        kept_lines = raw.split(b"\n")[:index]
        kept = b"\n".join(kept_lines) + (b"\n" if kept_lines else b"")
        self.path.write_bytes(kept)
        self._fsync_file()
        # Re-verify the kept prefix.
        self.open_and_verify(repair_torn=False)
        return {"bytes_truncated": len(bad_line), "torn_path": torn_copy.name, "note": why}

    def _fsync_file(self) -> None:
        descriptor = os.open(str(self.path), os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def append(self, event: Dict[str, Any], *, crash_after: str = "after_event_append") -> bytes:
        """Append one canonical line with O_APPEND + fsync. Returns the line bytes (no newline)."""
        if event.get("seq") != self.last_seq + 1:
            raise JournalError(E_JOURNAL_CHAIN,
                               f"refusing to append seq {event.get('seq')} after {self.last_seq}",
                               "reload the journal before appending")
        expected_prev = self.last_line_digest
        if event.get("prev_digest") != expected_prev:
            raise JournalError(E_JOURNAL_CHAIN, "event prev_digest does not match the journal tip",
                               "rebuild the event against the current tip")
        line = event_line(event)
        payload = line + b"\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        descriptor = os.open(str(self.path), flags, 0o644)
        try:
            written = os.write(descriptor, payload)
            if written != len(payload):
                raise JournalError(E_JOURNAL_CHAIN, "short write appending the journal",
                                   "check disk space; the journal may need repair")
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        self._events.append(event)
        self._lines.append(line)
        crash_maybe(crash_after)
        return line

    def find_idempotency(self, key: str) -> Optional[Dict[str, Any]]:
        """Return the event that carried `--idempotency-key`, if any."""
        for event in self._events:
            if event.get("idempotency_key") == key:
                return event
        return None

    def truncate_to(self, seq: int, backup_dir: Path) -> Path:
        """Truncate after `seq` (0 = empty). Backup the original; caller journals `journal_truncated`."""
        if seq < 0 or seq > self.last_seq:
            raise JournalError(E_JOURNAL_CHAIN, f"cannot truncate to seq {seq} (last is {self.last_seq})",
                               "choose a seq between 0 and the last event")
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"events.jsonl.before-truncate-{_file_stamp()}"
        if self.path.exists():
            backup.write_bytes(self.path.read_bytes())
        kept = self._lines[:seq]
        data = b"".join(line + b"\n" for line in kept)
        self.path.write_bytes(data)
        self._fsync_file()
        self._events = self._events[:seq]
        self._lines = kept
        return backup

    def replay(self, initial: Dict[str, Any], reduce_fn: Reducer) -> Dict[str, Any]:
        """Fold every event through `reduce_fn` starting from `initial` (pure)."""
        state = dict(initial)
        for event in self._events:
            state = reduce_fn(state, event)
        return state

