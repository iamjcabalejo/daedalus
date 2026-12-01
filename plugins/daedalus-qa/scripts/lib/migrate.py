"""Migration framework (daedalus-hardening-p1b AC-13; plan §3.10, §3.11). Python 3.8+, stdlib only.

Every persisted format carries a version. `migrate_file` moves one file from N-1 to N with a backup under
`<repo>/.workflow/backups/<UTC ts>/<repo-relative path>` (`backup`, which `artifacts.py sync` and `adopt` also use);
anything newer than N, or older than N-1, is refused with recovery steps (finish on the version that wrote it, or
restart). Upgraders are registered per kind and major in the artifact registry (`register` shares
`artifacts.register_upgrader`, so P1a's and P1c's formats use the same table). A 0.4.0 plan Markdown file ("plan/0")
migrates through the plan adopter, registered below.

Backups live in the repository (`.workflow/backups/`, kept out of commits by `.workflow/.gitignore`); a user file
passes `repo=<user folder>` and gets `<user>/.workflow/backups/<UTC ts>/`.
"""
from __future__ import annotations

import copy
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from . import artifacts, gitutil, planmd
from .artifacts import ArtifactError

BACKUPS_DIR = Path(".workflow") / "backups"
IGNORE_LINE = "backups/"
E_MIGRATE_BACKUP = "E_MIGRATE_BACKUP"
E_MIGRATE_FORMAT = "E_MIGRATE_FORMAT"

Adopter = Callable[[Path, bool, Optional[Path]], Dict[str, Any]]
_ADOPTERS: Dict[str, Adopter] = {}  # kind -> adopter for the unversioned ("/0") format


def register(kind: str, from_major: int, fn: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
    """Register the upgrader from `from_major` to the next major (it shares artifacts.register_upgrader)."""
    artifacts.register_upgrader(kind, from_major, fn)


def register_adopter(kind: str, fn: Adopter) -> None:
    """Register how an unversioned (major 0) file of `kind` becomes `/1`: `fn(path, dry_run, repo) -> report`."""
    _ADOPTERS[kind] = fn


def compat(kind: str, major: int) -> str:
    """`"ok"` for the current major, `"migrate"` for N-1 (an upgrader is registered) and for major 0 of a kind with
    an adopter, `"refuse"` otherwise (newer, older than N-1, or an unknown kind)."""
    if kind not in artifacts.kinds() or not isinstance(major, int) or isinstance(major, bool) or major < 0:
        return "refuse"
    current = artifacts.current_major(kind)
    if major == current:
        return "ok"
    entry = artifacts._entry(kind)
    if major == current - 1 and major in entry.schemas and major in entry.upgraders:
        return "migrate"
    if major == 0 and kind in _ADOPTERS and current == 1:
        return "migrate"
    return "refuse"


def _refusal(where: Path, kind: str, major: int) -> ArtifactError:
    current = artifacts.current_major(kind)
    reads = f"/{current}" if current == 1 else f"/{current - 1} and /{current}"
    if major > current:
        return ArtifactError(
            artifacts.E_SCHEMA_VERSION,
            f"{where} is daedalus.{kind}/{major}, written by a newer Daedalus (this one migrates /{current - 1} to "
            f"/{current} and reads {reads})",
            "upgrade Daedalus, or finish the work on the version that wrote it; nothing was changed")
    return ArtifactError(
        artifacts.E_SCHEMA_VERSION,
        f"{where} is daedalus.{kind}/{major}, older than the supported range ({reads})",
        "migrate it with the Daedalus version that wrote it (one major at a time), or restart; nothing was changed")


def _migrate_json(path: Path, dry_run: bool, repo: Optional[Path]) -> Dict[str, Any]:
    doc = artifacts._read_json(path)
    if not isinstance(doc, dict):
        raise ArtifactError(artifacts.E_ARTIFACT_INVALID, f"{path} isn't a JSON object", "artifacts are JSON objects")
    kind, major = artifacts.parse_schema_id(doc.get("schema"))
    if kind not in artifacts.kinds():
        raise ArtifactError(artifacts.E_ARTIFACT_KIND, f"{path} is a daedalus.{kind}, which this Daedalus doesn't know",
                            "use one of: " + ", ".join(artifacts.kinds()))
    current = artifacts.current_major(kind)
    base = {"path": str(path), "kind": kind, "from": major, "to": current, "dry_run": dry_run,
            "migrated": False, "backup": None}
    if major == current:
        artifacts.validate_obj(doc, kind, major)
        return dict(base, status="current", note="already the current version; nothing to do")
    if compat(kind, major) != "migrate":
        raise _refusal(path, kind, major)
    artifacts.validate_obj(doc, kind, major)
    upgraded = artifacts._entry(kind).upgraders[major](copy.deepcopy(doc))
    if not isinstance(upgraded, dict):
        raise ArtifactError(artifacts.E_ARTIFACT_UPGRADE, f"the upgrader for daedalus.{kind}/{major} returned "
                            f"{type(upgraded).__name__}, not an object", "report this as a Daedalus bug")
    upgraded["schema"] = f"daedalus.{kind}/{current}"
    try:
        artifacts.validate_obj(upgraded, kind, current)
    except ArtifactError as err:
        raise ArtifactError(artifacts.E_ARTIFACT_UPGRADE, f"upgrading {path} from /{major} to /{current} gave an "
                            f"invalid document: {err.message}", "report this as a Daedalus bug; the file was not "
                            "changed", err.errors) from err
    report = dict(base, status="would-migrate" if dry_run else "migrated",
                  digest_before=artifacts.digest(doc), digest_after=artifacts.digest(upgraded))
    if dry_run:
        return report
    root = Path(os.path.realpath(str(repo))) if repo is not None else artifacts._repo_root(path)
    try:
        folder = backup(root, [path])
    except OSError as err:
        raise ArtifactError(E_MIGRATE_BACKUP, f"cannot back up {path}: {err.strerror or err}; the file was not changed",
                            "check the backup folder is writable, then migrate again") from err
    artifacts._atomic_write(path, artifacts._json_text(upgraded))
    artifacts.load(path, kind)  # the written file reads back as the current version
    return dict(report, migrated=True, backup=str(folder) if folder else None)


def _migrate_markdown(path: Path, dry_run: bool, repo: Optional[Path]) -> Dict[str, Any]:
    text = artifacts._read_text(path)
    if planmd.has_fences(text):
        return {"path": str(path), "kind": "plan", "from": 1, "to": 1, "dry_run": dry_run, "migrated": False,
                "backup": None, "status": "current", "note": "the plan already has contract fences; use `check` and `sync`"}
    adopter = _ADOPTERS.get("plan")
    if adopter is None:
        raise ArtifactError(E_MIGRATE_FORMAT, f"no adopter is registered for {path.name}", "adopt it with `artifacts.py adopt`")
    report = adopter(path, dry_run, repo)
    return dict(report, path=str(path), kind="plan", **{"from": 0, "to": 1}, dry_run=dry_run,
                status="would-migrate" if dry_run else "migrated", migrated=bool(report.get("wrote")),
                backup=report.get("backup"))


def migrate_file(path: Union[str, Path], dry_run: bool = False) -> Dict[str, Any]:
    """Move one file from N-1 to N with a backup under `.workflow/backups/<UTC ts>/`; return the report
    `{path, kind, from, to, status (current | would-migrate | migrated), migrated, dry_run, backup}`.
    A `.json` artifact is upgraded by its registered upgrader; a 0.4.0 plan `.md` goes through the plan adopter.
    Newer than N or older than N-1: E_SCHEMA_VERSION with recovery steps, nothing written. `dry_run` writes nothing
    (no backup either). The backup goes to the file's repository; `migrate_in` names another folder."""
    return migrate_in(path, None, dry_run)


def migrate_in(path: Union[str, Path], repo: Optional[Union[str, Path]], dry_run: bool = False) -> Dict[str, Any]:
    """`migrate_file` with an explicit folder for `.workflow/backups/` (a user file passes the user folder)."""
    target = Path(path)
    folder = Path(repo) if repo is not None else None
    if target.suffix.lower() == ".md":
        return _migrate_markdown(target, dry_run, folder)
    return _migrate_json(target, dry_run, folder)


# ---------- the plan adopter (§3.10: "plan/0" -> plan/1) ----------

def _adopt_plan(path: Path, dry_run: bool, repo: Optional[Path]) -> Dict[str, Any]:
    return artifacts.adopt_plan(path, write=not dry_run, repo=repo)


register_adopter("plan", _adopt_plan)


# ---------- backups (§3.10) ----------

def utc_stamp(now: Optional[float] = None) -> str:
    """`20261201T100000Z` for the given epoch seconds (now by default)."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() if now is None else now))


def ensure_backups_ignored(repo: Union[str, Path]) -> None:
    """Keep `.workflow/backups/` out of commits: add `backups/` to `.workflow/.gitignore` once."""
    gitutil.ensure_ignored(Path(repo), [IGNORE_LINE])


def _ensure_ignored(repo: Path) -> None:
    ensure_backups_ignored(repo)


def backup(repo: Union[str, Path], paths: Iterable[Union[str, Path]], stamp: Optional[str] = None) -> Optional[Path]:
    """Copy each existing file of `paths` (inside `repo`) to `<repo>/.workflow/backups/<UTC ts>/<repo-relative
    path>` and return that folder, or None when none of the files exists. A second backup in the same second gets
    a `-2`, `-3` … suffix, so one never overwrites another. Raises OSError when a copy fails (the caller must stop
    before overwriting anything)."""
    root = Path(os.path.realpath(str(repo)))
    present: List[Path] = []
    for item in paths:
        path = Path(os.path.realpath(str(item)))
        if path.is_file():
            present.append(path)
    if not present:
        return None
    base = stamp or utc_stamp()
    folder = root / BACKUPS_DIR / base
    attempt = 1
    while True:
        try:
            folder.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            attempt += 1
            folder = root / BACKUPS_DIR / f"{base}-{attempt}"
    for path in present:
        try:
            relative = path.relative_to(root)
        except ValueError:
            relative = Path(path.name)
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(target))
    _ensure_ignored(root)
    return folder
