"""Evidence records (daedalus-hardening-p1b AC-12; plan §3.9, §3.11). Python 3.8+, stdlib only.

A record binds a claim (a role's JSON, a recorded human decision) to the tree it describes: digests, ids, statuses
and counts, never source text, prompts, command text or ticket text. The class (`claim`, `local`, `ci`, `human`) is
chosen by the writer function (`write_claim`, `write_human`; P2 adds `write_local`), never by a caller's fields,
input or configuration. Files are created once with O_EXCL and fsync; the writer doesn't take the run lock.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from . import artifacts
from .artifacts import ArtifactError
from .version import DAEDALUS_VERSION

E_EVIDENCE_FIELD = "E_EVIDENCE_FIELD"
E_EVIDENCE_WRITE = "E_EVIDENCE_WRITE"

EVIDENCE_DIR = "evidence"
CLASSES = ("claim", "local", "ci", "human")
# Fields only the writer sets. Passing one is refused rather than ignored, so a caller can't believe it took effect.
WRITER_FIELDS = ("schema", "class", "evidence_id", "ts", "daedalus_version")
DIGEST_KEYS = ("plan", "policy", "commands", "input", "test_def")
ID_ATTEMPTS = 8


def _utc_now() -> float:
    return time.time()


def _stamp(now: float) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))


def _iso(now: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def _plain_fingerprint(value: Any) -> Any:
    """A `fingerprint.Fingerprint` (or anything with overall and roots) as the record's `{overall, roots}`."""
    if isinstance(value, dict):
        return value
    overall, roots = getattr(value, "overall", None), getattr(value, "roots", None)
    if overall is not None and roots is not None:
        return {"overall": overall, "roots": dict(roots)}
    return value


def _build(evidence_class: str, fields: Dict[str, Any], now: float) -> Dict[str, Any]:
    forbidden = [name for name in WRITER_FIELDS if name in fields]
    if forbidden:
        raise ArtifactError(E_EVIDENCE_FIELD, f"{', '.join(forbidden)} can't be set by the caller (the writer function "
                            "chooses the class and stamps the record)", "remove it; use write_claim or write_human")
    record: Dict[str, Any] = {
        "schema": "daedalus.evidence/1",
        "evidence_id": f"ev-{_stamp(now)}-{os.urandom(4).hex()}",
        "class": evidence_class,
        "base_revision": None, "head_sha": None, "digests": {}, "toolchain": {}, "enforcement": "absent",
        "ts": _iso(now), "daedalus_version": DAEDALUS_VERSION, "legacy": False,
    }
    record.update(fields)
    if "source_fingerprint" in record:
        record["source_fingerprint"] = _plain_fingerprint(record["source_fingerprint"])
    return record


def _write(run_dir: Union[str, Path], evidence_class: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    folder = Path(run_dir) / EVIDENCE_DIR
    now = _utc_now()
    record = _build(evidence_class, fields, now)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise ArtifactError(E_EVIDENCE_WRITE, f"cannot create {folder}: {err.strerror or err}",
                            "check the run folder exists and is writable") from err
    for attempt in range(ID_ATTEMPTS):
        if attempt:
            record["evidence_id"] = f"ev-{_stamp(now)}-{os.urandom(4).hex()}"
        artifacts.validate_obj(record, "evidence")
        target = folder / f"{record['evidence_id']}.json"
        try:
            descriptor = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue                                    # write-once: never replace a record, pick another id
        except OSError as err:
            raise ArtifactError(E_EVIDENCE_WRITE, f"cannot create {target}: {err.strerror or err}",
                                "check the run folder is writable") from err
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                handle.write(artifacts._json_text(record))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as err:
            try:
                os.unlink(str(target))
            except OSError:
                pass
            raise ArtifactError(E_EVIDENCE_WRITE, f"cannot write {target}: {err.strerror or err}",
                                "check free space and permissions; no record was kept") from err
        _fsync_dir(folder)
        return record
    raise ArtifactError(E_EVIDENCE_WRITE, f"no free evidence id in {folder} after {ID_ATTEMPTS} tries", "retry")


def _fsync_dir(folder: Path) -> None:
    try:
        descriptor = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass                                            # some filesystems can't fsync a directory; the file is synced
    finally:
        os.close(descriptor)


def write_claim(run_dir: Union[str, Path], **fields: Any) -> Dict[str, Any]:
    """Create `evidence/<id>.json` once (O_EXCL) with class `claim`; the class is never taken from `fields`.
    Required: kind, run_id, step_id, attempt, source_fingerprint, result; the rest has defaults. Returns the
    record. Invalid records raise E_ARTIFACT_INVALID and write nothing."""
    return _write(run_dir, "claim", fields)


def write_human(run_dir: Union[str, Path], **fields: Any) -> Dict[str, Any]:
    """The same with class `human` (a recorded decision; advisory in CI)."""
    return _write(run_dir, "human", fields)


def _current_digest(current: Dict[str, Any], key: str) -> Optional[str]:
    nested = current.get("digests")
    if isinstance(nested, dict) and nested.get(key) is not None:
        return nested[key]
    flat = current.get(key)
    return flat if isinstance(flat, str) else None


def freshness(record: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    """`{fresh, stale_fields[]}`: every digest the record carries against `current`.

    `current` holds `source_fingerprint {overall, roots}`, `digests {plan, policy, commands, input, test_def}` and
    `head_sha` (flat `overall`, `roots`, `plan`, … work too), plus `dirty` for the working tree.
    Fresh means every digest the record carries equals the current one. When the record names roots, each named
    root is compared and the overall digest isn't (a change in another root doesn't stale it). `legacy: true` is
    never fresh; a `scope: head` record over a dirty tree is stale, and so is one whose head moved."""
    stale: List[str] = []
    if record.get("legacy") is True:
        return {"fresh": False, "stale_fields": ["legacy"]}
    held = record.get("source_fingerprint") or {}
    wanted_roots = held.get("roots") or {}
    now_fp = current.get("source_fingerprint") if isinstance(current.get("source_fingerprint"), dict) else current
    now_roots = now_fp.get("roots") or {}
    if wanted_roots:
        for root in sorted(wanted_roots):
            if now_roots.get(root) != wanted_roots[root]:
                stale.append(f"source_fingerprint.roots.{root}")
    elif held.get("overall") != now_fp.get("overall"):
        stale.append("source_fingerprint.overall")
    for key, value in sorted((record.get("digests") or {}).items()):
        if value is not None and _current_digest(current, key) != value:
            stale.append(f"digests.{key}")
    if record.get("scope") == "head":
        if current.get("dirty") is True:
            stale.append("scope")
        if current.get("head_sha") is not None and record.get("head_sha") != current.get("head_sha"):
            stale.append("head_sha")
    return {"fresh": not stale, "stale_fields": stale}


def load_all(run_dir: Union[str, Path]) -> List[Dict[str, Any]]:
    """Every record under `<run_dir>/evidence/`, validated, oldest first (by `ts`, then id). A missing folder is an
    empty list; an invalid or unreadable record raises ArtifactError naming the file."""
    folder = Path(run_dir) / EVIDENCE_DIR
    if not folder.is_dir():
        return []
    records = [artifacts.load(path, "evidence") for path in sorted(folder.glob("ev-*.json"))]
    return sorted(records, key=lambda r: (r["ts"], r["evidence_id"]))
