"""Versioned artifacts: canonical JSON, the kind registry, the N / N-1 reader and the role-output, plan and
report entry points (daedalus-hardening-p1b: AC-3, AC-4, AC-5, AC-8, AC-9; plan §3.3-§3.5, §3.11).
Python 3.8+, stdlib only.

Chunk 1 (T1, T4): `canonical_bytes`, `digest`, `schema_dir`, `register_kind`, `register_upgrader`,
`current_major`, `kinds`, `check_obj`, `validate_obj`, `load`, `qualify_ac`.
Chunk 2 (T6-T9): `render`, `write_report`, `check_report`, `check_review` (T6); `extract` and the test-report
semantic check (T7); `load_plan`, `check_plan`, `inspect_plan`, `sync_plan`, `adopt_plan` (T8, T9; the grammar is in
`lib/planmd.py`, the 0.4.0 adopter in `lib/planadopt.py`).

Every persisted artifact carries `schema: "daedalus.<kind>/<major>"`. A kind's current major is the highest one
registered. `load` accepts the current major N and N-1 (N-1 is validated against its own schema, then upgraded in
memory by the kind's registered upgrader) and refuses anything else with E_SCHEMA_VERSION and a fix.
Errors are `ArtifactError` (code, message, fix).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple, Union

from . import planadopt, planmd
from . import schema as schemalib

E_SCHEMA_VERSION = "E_SCHEMA_VERSION"
E_SCHEMA_DIR_MISSING = "E_SCHEMA_DIR_MISSING"
E_ARTIFACT_KIND = "E_ARTIFACT_KIND"
E_ARTIFACT_READ = "E_ARTIFACT_READ"
E_ARTIFACT_INVALID = "E_ARTIFACT_INVALID"
E_ARTIFACT_UPGRADE = "E_ARTIFACT_UPGRADE"
E_ROLE_OUTPUT_INVALID = "E_ROLE_OUTPUT_INVALID"
E_AC_ID = "E_AC_ID"
E_REPORT_STALE = "E_REPORT_STALE"
E_REPORT_EDITED = "E_REPORT_EDITED"
E_REPORT_MARKERS = "E_REPORT_MARKERS"
E_REVIEW_DISAGREES = "E_REVIEW_DISAGREES"
E_ARTIFACT_DIVERGED = "E_ARTIFACT_DIVERGED"
E_ARTIFACT_WRITE = "E_ARTIFACT_WRITE"
E_PLAN_LEGACY = "E_PLAN_LEGACY"
E_PLAN_INVALID = "E_PLAN_INVALID"
E_PLAN_SYNC = "E_PLAN_SYNC"
E_ADOPT_AMBIGUOUS = "E_ADOPT_AMBIGUOUS"

# The check commands the test step owns (plan §3.5); a trusted, safe `build` joins them in the runnable list only.
TEST_CHECK_COMMANDS = ("test", "lint", "typecheck")

SCHEMA_ID_RE = re.compile(r"^daedalus\.([a-z][a-z0-9-]*)/([0-9]+)$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
AC_RE = re.compile(r"^(?:AC-)?([0-9]+)$")
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024

# Kinds whose major-1 schema file ships in skills/workflow-artifacts/schemas/ (plan §3.3). P1c adds
# run-manifest, run-state, event and usage through register_kind.
SHIPPED_KINDS = (
    "plan", "task", "handoff", "test-report", "review-findings", "review", "qa-cases", "qa", "evidence",
    "policy", "trust", "gate", "waiver", "escalation", "capability", "context",
)

Renderer = Callable[[Dict[str, Any]], str]
Upgrader = Callable[[Dict[str, Any]], Dict[str, Any]]
Semantic = Callable[[Dict[str, Any], Optional[Dict[str, Any]]], List[str]]


class ArtifactError(Exception):
    """An artifact problem with a stable code and a fix (`{code, message, fix}` on the CLI)."""

    def __init__(self, code: str, message: str, fix: str, errors: Optional[List[Dict[str, str]]] = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.fix = fix
        self.errors: List[Dict[str, str]] = errors or []

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": self.code, "message": self.message, "fix": self.fix}
        if self.errors:
            out["errors"] = self.errors
        return out


class RoleOutputError(ArtifactError):
    """A role's reply didn't carry a valid block of the expected kind (AC-5); `.errors` lists what to fix."""

    def __init__(self, message: str, errors: List[str], fix: str = "") -> None:
        super().__init__(E_ROLE_OUTPUT_INVALID, message,
                         fix or "send the role one follow-up naming these errors; accept its second answer",
                         [{"pointer": "", "message": text} for text in errors])
        self.messages = list(errors)


class CheckResult(NamedTuple):
    """`check_plan` result: status is ok | diverged | invalid | legacy; sections names the differing ones."""

    status: str
    sections: List[str]


# ---------- canonical JSON and digests (§3.4) ----------

def canonical_bytes(obj: Any) -> bytes:
    """Sorted keys, compact separators, UTF-8 without escaping, NaN and infinity refused (raises ValueError)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def digest(obj: Any) -> str:
    """`sha256:<hex>` of the canonical bytes."""
    return "sha256:" + hashlib.sha256(canonical_bytes(obj)).hexdigest()


def digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# ---------- schema lookup ----------

def _scripts_dir() -> Path:
    return Path(os.path.realpath(__file__)).parent.parent


def schema_dir(scripts_dir: Optional[Union[str, Path]] = None) -> Path:
    """The first existing of `<scripts>/../skills/workflow-artifacts/schemas/` (script installs and the `daedalus`
    plugin) and `<scripts>/schemas/` (the `daedalus-qa` plugin's copy). `<scripts>` is the entry point's own real
    directory. Neither: E_SCHEMA_DIR_MISSING."""
    base = Path(os.path.realpath(str(scripts_dir))) if scripts_dir is not None else _scripts_dir()
    candidates = [base.parent / "skills" / "workflow-artifacts" / "schemas", base / "schemas"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise ArtifactError(E_SCHEMA_DIR_MISSING,
                        "no artifact schema folder found next to " + str(base) + " (looked in "
                        + ", ".join(str(c) for c in candidates) + ")",
                        "reinstall; the plugin build is incomplete")


# ---------- registry (§3.3) ----------

class _Kind:
    def __init__(self, name: str) -> None:
        self.name = name
        self.schemas: Dict[int, Union[str, Path]] = {}
        self.renderer: Optional[Renderer] = None
        self.upgraders: Dict[int, Upgrader] = {}
        self.semantic: Optional[Semantic] = None


_REGISTRY: Dict[str, _Kind] = {}
_SCHEMA_CACHE: Dict[Tuple[str, int, int], "schemalib.Schema"] = {}


def register_kind(kind: str, major: int, schema_path: Union[str, Path], renderer: Optional[Renderer] = None) -> None:
    """Register `daedalus.<kind>/<major>`: its schema file (a relative path is looked up in `schema_dir()`) and
    optionally the kind's Markdown renderer. The kind's current major is the highest registered. Registering a
    major again replaces it (the freeze rule is a release rule, not enforced here)."""
    if not re.match(r"^[a-z][a-z0-9-]*$", kind) or not isinstance(major, int) or isinstance(major, bool) or major < 1:
        raise ArtifactError(E_ARTIFACT_KIND, f"can't register kind {kind!r} major {major!r}",
                            "use a lowercase kind name and a major >= 1")
    entry = _REGISTRY.setdefault(kind, _Kind(kind))
    entry.schemas[major] = schema_path
    if renderer is not None:
        entry.renderer = renderer


def register_upgrader(kind: str, from_major: int, fn: Upgrader) -> None:
    """Register the in-memory upgrader that turns a `from_major` document of `kind` into the next major."""
    _entry(kind).upgraders[from_major] = fn


def register_semantic(kind: str, fn: Semantic) -> None:
    """Register extra checks `validate_obj` runs after the schema for the kind's current major: `fn(obj, context)`
    returns error strings."""
    _entry(kind).semantic = fn


def kinds() -> List[str]:
    return sorted(_REGISTRY)


def current_major(kind: str) -> int:
    return max(_entry(kind).schemas)


def _entry(kind: str) -> _Kind:
    entry = _REGISTRY.get(kind)
    if entry is None:
        raise ArtifactError(E_ARTIFACT_KIND, f"unknown artifact kind {kind!r}",
                            "use one of: " + ", ".join(kinds()))
    return entry


def _schema_for(kind: str, major: int) -> "schemalib.Schema":
    entry = _entry(kind)
    path = entry.schemas.get(major)
    if path is None:
        raise ArtifactError(E_SCHEMA_VERSION, f"daedalus.{kind}/{major} has no registered schema",
                            f"supported: {', '.join(f'/{m}' for m in sorted(entry.schemas))}")
    full = Path(path)
    if not full.is_absolute():
        full = schema_dir() / full
    try:
        info = os.stat(str(full))
    except OSError as err:
        raise ArtifactError(E_SCHEMA_DIR_MISSING, f"schema file {full} is missing: {err.strerror or err}",
                            "reinstall; the plugin build is incomplete") from err
    key = (str(full), info.st_mtime_ns, info.st_size)
    cached = _SCHEMA_CACHE.get(key)
    if cached is None:
        try:
            cached = schemalib.load(full)
        except schemalib.SchemaError as err:
            raise ArtifactError(err.code, err.message, err.fix) from err
        _SCHEMA_CACHE[key] = cached
    return cached


def parse_schema_id(value: Any) -> Tuple[str, int]:
    """`daedalus.<kind>/<major>` → (kind, major), or E_ARTIFACT_KIND."""
    match = SCHEMA_ID_RE.match(value) if isinstance(value, str) else None
    if match is None:
        shown = str(value)[:60]
        raise ArtifactError(E_ARTIFACT_KIND, f"`schema` is {shown!r}, not daedalus.<kind>/<major>",
                            "set `schema` to e.g. daedalus.plan/1")
    return match.group(1), int(match.group(2))


# ---------- validation ----------

def check_obj(obj: Any, kind: str, major: Optional[int] = None,
              context: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """Every error for `obj` against the kind's schema (the current major by default) as {pointer, message}; the
    kind's semantic checks run only for the current major and only when the schema passed."""
    entry = _entry(kind)
    use = current_major(kind) if major is None else major
    compiled = _schema_for(kind, use)
    errors = [{"pointer": err.pointer or "/", "message": err.message} for err in compiled.validate(obj)]
    if not errors and entry.semantic is not None and use == current_major(kind):
        errors = [{"pointer": "", "message": text} for text in entry.semantic(obj, context)]
    return errors


def validate_obj(obj: Any, kind: str, major: Optional[int] = None, context: Optional[Dict[str, Any]] = None) -> None:
    """Raise ArtifactError(E_ARTIFACT_INVALID, errors=[{pointer, message}, …]) unless `obj` is a valid `kind`."""
    errors = check_obj(obj, kind, major, context)
    if errors:
        shown = "; ".join(f"{e['pointer']}: {e['message']}" for e in errors[:5])
        more = f" (+{len(errors) - 5} more)" if len(errors) > 5 else ""
        raise ArtifactError(E_ARTIFACT_INVALID, f"not a valid daedalus.{kind}: {shown}{more}",
                            "fix the listed fields", errors)


def _read_json(path: Path) -> Any:
    try:
        size = os.stat(str(path)).st_size
        if size > MAX_ARTIFACT_BYTES:
            raise ArtifactError(E_ARTIFACT_READ, f"{path} is {size} bytes (limit {MAX_ARTIFACT_BYTES})",
                                "artifacts are small; check you passed the right file")
        with open(str(path), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as err:
        raise ArtifactError(E_ARTIFACT_READ, f"cannot read {path}: {err}",
                            "check the path and that the file is valid JSON") from err


def load(path: Union[str, Path], kind: Optional[str] = None) -> Dict[str, Any]:
    """Read an artifact. The current major is validated as is; N-1 is validated against its own schema, then
    upgraded in memory (and validated again against the current schema). Newer or older majors are refused with
    E_SCHEMA_VERSION and a recovery step. `kind` makes a different kind an E_ARTIFACT_KIND error."""
    where = Path(path)
    doc = _read_json(where)
    if not isinstance(doc, dict):
        raise ArtifactError(E_ARTIFACT_INVALID, f"{where} isn't a JSON object", "artifacts are JSON objects")
    found_kind, major = parse_schema_id(doc.get("schema"))
    if kind is not None and kind != found_kind:
        raise ArtifactError(E_ARTIFACT_KIND, f"{where} is a daedalus.{found_kind}, expected daedalus.{kind}",
                            f"pass a daedalus.{kind} file")
    entry = _entry(found_kind)
    current = current_major(found_kind)
    if major == current:
        validate_obj(doc, found_kind, major)
        return doc
    if major == current - 1 and major in entry.schemas:
        validate_obj(doc, found_kind, major)
        upgrader = entry.upgraders.get(major)
        if upgrader is None:
            raise ArtifactError(E_SCHEMA_VERSION, f"no upgrader from daedalus.{found_kind}/{major} to /{current}",
                                "upgrade Daedalus, or migrate the file with `artifacts.py migrate`")
        upgraded = upgrader(copy.deepcopy(doc))
        upgraded["schema"] = f"daedalus.{found_kind}/{current}"
        try:
            validate_obj(upgraded, found_kind, current)
        except ArtifactError as err:
            raise ArtifactError(E_ARTIFACT_UPGRADE, f"upgrading {where} from /{major} to /{current} gave an invalid "
                                f"document: {err.message}", "report this as a Daedalus bug", err.errors) from err
        return upgraded
    reads = f"/{current}" if current == 1 else f"/{current - 1} and /{current}"
    if major > current:
        raise ArtifactError(E_SCHEMA_VERSION,
                            f"{where} is daedalus.{found_kind}/{major}, written by a newer Daedalus "
                            f"(this one reads {reads})",
                            "upgrade Daedalus, or finish on the version that wrote it")
    raise ArtifactError(E_SCHEMA_VERSION,
                        f"{where} is daedalus.{found_kind}/{major}, older than the supported range ({reads})",
                        "migrate it with the Daedalus version that wrote it, or restart")


# ---------- AC ids (§3.5, PF-7) ----------

def qualify_ac(slug: str, ac_id: Union[str, int]) -> str:
    """`<plan-slug>:AC-<n>` from the plan's file stem and a bare id (`AC-3`, `3` or 3)."""
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise ArtifactError(E_AC_ID, f"{slug!r} isn't a plan slug", "use the plan file's stem, e.g. user-profile")
    match = AC_RE.match(str(ac_id))
    if match is None:
        raise ArtifactError(E_AC_ID, f"{ac_id!r} isn't an AC id", "use AC-<n>")
    return f"{slug}:AC-{int(match.group(1))}"


# ---------- small file helpers ----------

def _read_text(path: Union[str, Path]) -> str:
    try:
        size = os.stat(str(path)).st_size
        if size > MAX_ARTIFACT_BYTES:
            raise ArtifactError(E_ARTIFACT_READ, f"{path} is {size} bytes (limit {MAX_ARTIFACT_BYTES})",
                                "check you passed the right file")
        with open(str(path), encoding="utf-8", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as err:
        raise ArtifactError(E_ARTIFACT_READ, f"cannot read {path}: {err}",
                            "check the path and that the file is UTF-8 text") from err


def _write_temp(target: Path, data: str) -> Path:
    """Write `data` to a temporary file next to `target` (same filesystem, so `os.replace` is atomic)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        try:
            mode = os.stat(str(target)).st_mode & 0o777 if target.exists() else 0o644
            os.chmod(name, mode)
        except OSError:
            pass
    except OSError:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
    return Path(name)


def _atomic_write(target: Path, data: str) -> None:
    temp = _write_temp(target, data)
    try:
        os.replace(str(temp), str(target))
    except OSError:
        try:
            os.unlink(str(temp))
        except OSError:
            pass
        raise


def _json_text(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _repo_root(path: Union[str, Path], explicit: Optional[Union[str, Path]] = None) -> Path:
    """The repository a file belongs to: `explicit`, else the nearest folder with `.git`, else the folder two above
    a `docs/plans/` file, else the file's own folder."""
    if explicit is not None:
        return Path(os.path.realpath(str(explicit)))
    folder = Path(os.path.realpath(str(path))).parent
    for candidate in [folder] + list(folder.parents):
        if (candidate / ".git").exists():
            return candidate
    if folder.name == "plans" and folder.parent.name == "docs":
        return folder.parent.parent
    return folder


def _error_line(errors: List[Dict[str, str]], limit: int = 5) -> str:
    shown = "; ".join((f"{e.get('pointer') or e.get('section') or ''}: {e.get('message', '')}").lstrip(": ")
                      for e in errors[:limit])
    return shown + (f" (+{len(errors) - limit} more)" if len(errors) > limit else "")


# ---------- rendered reports (§3.5, AC-4) ----------

JSON_MARKER_RE = re.compile(r"^<!-- daedalus:json kind=([a-z][a-z0-9-]*) sha256=(sha256:[0-9a-f]{64}) -->$")
RENDER_MARKER_RE = re.compile(r"^<!-- daedalus:render sha256=(sha256:[0-9a-f]{64}) -->$")


def _t(value: Any) -> str:
    """One line of inline text that can't forge or close a marker comment."""
    return " ".join(str(value).split()).replace("<!--", "&lt;!--").replace("-->", "--&gt;")


def _cell(value: Any) -> str:
    return _t(value).replace("|", "\\|")


def _code(value: Any) -> str:
    text = _t(value)
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _bullets(lines: List[str], title: str, items: List[str], level: str = "##") -> None:
    if items:
        lines += [f"{level} {title}", ""] + [f"- {item}" for item in items] + [""]


def _render_handoff(obj: Dict[str, Any]) -> str:
    packs = obj.get("packs") or []
    lines = [f"# Implementer handoff — Layer: {_t(obj['layer'])}" + (f" ({_t(', '.join(packs))})" if packs else ""),
             "", f"- **Status:** {obj['status']}", ""]
    _bullets(lines, "Files changed", [f"{_code(f['path'])} — {_t(f['summary'])}" if f["summary"] else _code(f["path"])
                                      for f in obj["files_changed"]])
    lines += ["## Acceptance criteria", "",
              f"- **Done:** {', '.join(_t(a) for a in obj['ac_done']) or 'none'}",
              f"- **Deferred:** {', '.join(_t(a) for a in obj['ac_deferred']) or 'none'}", ""]
    _bullets(lines, "AC covered by tests", [f"{_t(c['ac'])} → " + (", ".join(_code(t) for t in c["tests"]) or "no test named")
                                            for c in obj["ac_covered"]], "###")
    _bullets(lines, "Commands run", [f"{_code(c['command'])} → {c['status']}" + (f" — {_t(c['summary'])}" if c.get("summary") else "")
                                     for c in obj["commands_run"]])
    for key, title in (("contracts", "Contracts produced"), ("done", "Done"), ("deferred", "Deferred"),
                       ("assumptions", "Assumptions"), ("env", "Env and config"), ("blocked", "Blocked or needs another layer")):
        _bullets(lines, title, [_t(item) for item in obj.get(key) or []])
    return "\n".join(lines).rstrip("\n")


def _render_test_report(obj: Dict[str, Any]) -> str:
    lines = ["# Test report", "", f"- **Verdict:** {obj['verdict']}", ""]
    for root in obj["roots"]:
        lines += [f"## Root {_code(root['path'])}", "", "| Command | Status | Exit | Summary |", "|---|---|---|---|"]
        for command in root["commands"]:
            exit_code = "" if command.get("exit") is None else str(command["exit"])
            lines.append(f"| {_cell(command['name'])} | {command['status']} | {exit_code} | {_cell(command.get('summary', ''))} |")
        lines.append("")
    if obj["failures"]:
        lines += ["## Failures", "", "| Id | Command | Pre-existing | Evidence |", "|---|---|---|---|"]
        for failure in obj["failures"]:
            lines.append(f"| {_cell(failure['id'])} | {_cell(failure['command'])} | "
                         f"{'yes' if failure['pre_existing'] else 'no'} | {_cell(failure.get('evidence') or '')} |")
        lines.append("")
    if obj["ac_coverage"]:
        lines += ["## AC coverage", "", "| AC | Status | Tests |", "|---|---|---|"]
        for row in obj["ac_coverage"]:
            lines.append(f"| {_cell(row['ac'])} | {row['status']} | {_cell(', '.join(row['tests']))} |")
        lines.append("")
    _bullets(lines, "Tests written", [_code(t) for t in obj["tests_written"]])
    return "\n".join(lines).rstrip("\n")


def _render_qa(obj: Dict[str, Any]) -> str:
    plan = (obj.get("plan_ref") or {}).get("path") or f"docs/plans/{obj['slug']}.md"
    stamp = obj["ts"].replace("T", " ")[:16]
    lines = [f"# Manual QA: {_t(obj['slug'])} — run {obj['run']}", "",
             f"- **Plan:** {_code(plan)}",
             f"- **Date (UTC):** {stamp}",
             f"- **Commit:** {_t(obj['commit'])} (uncommitted changes: {'yes' if obj['dirty'] else 'no'})",
             f"- **Base URL / API:** {obj['base_url_kind']}",
             f"- **Auth:** mode {obj['auth_mode']}",
             f"- **Design reference:** {_code(obj['design_reference']) if obj['design_reference'] else 'none'}",
             f"- **Source fingerprint:** {_code(obj['source_fingerprint']['overall'])}",
             f"- **Verdict:** {obj['verdict']}", "",
             "## Results", "", "| AC | Case | Verdict | Evidence | Note |", "|---|---|---|---|---|"]
    for case in obj["cases"]:
        evidence = ", ".join(_code(e) for e in case["evidence"])
        lines.append(f"| {_cell(case['ac'])} | {_cell(case['case'])} | {case['verdict']} | {evidence} | {_cell(case.get('note', ''))} |")
    lines += ["", "## Cases", ""]
    for case in obj["cases"]:
        lines += [f"### {_t(case['ac'])} — {_t(case['case'])}", "", f"- **Route:** {_t(case['route'])}"]
        if case.get("preconditions"):
            lines.append(f"- **Preconditions / data:** {_t(case['preconditions'])}")
        if case.get("steps"):
            lines.append("- **Steps:**")
            lines += [f"  {number}. {_t(step)}" for number, step in enumerate(case["steps"], 1)]
        lines += [f"- **Expected (from AC):** {_t(case['expected'])}", f"- **Actual:** {_t(case['actual'])}",
                  f"- **Evidence:** " + (", ".join(_code(e) for e in case["evidence"]) or "none"),
                  f"- **Console / network:** {_t(case.get('console') or 'none')}", ""]
    if obj.get("mockup_comparison"):
        lines += ["## Mockup comparison", "", "| Element (AC) | Mockup | Actual | Result |", "|---|---|---|---|"]
        lines += [f"| {_cell(r['element'])} | {_cell(r['mockup'])} | {_cell(r['actual'])} | {_cell(r['result'])} |"
                  for r in obj["mockup_comparison"]]
        lines.append("")
    failed = [c for c in obj["cases"] if c["verdict"] == "FAIL"]
    if failed:
        lines += ["## Rework items", "", "| Severity | AC | Suspected file | Required change | Evidence |", "|---|---|---|---|---|"]
        lines += [f"| Critical | {_cell(c['ac'])} | — | {_cell('Expected: ' + c['expected'] + ' — actual: ' + c['actual'])} | "
                  f"{_cell(', '.join(c['evidence']))} |" for c in failed]
        lines.append("")
    if obj.get("blocked"):
        lines += ["## Blocked", "", "| Case | Blocker | User action needed |", "|---|---|---|"]
        lines += [f"| {_cell(b['case'])} | {_cell(b['blocker'])} | {_cell(b['user_action'])} |" for b in obj["blocked"]]
        lines.append("")
    _bullets(lines, "Observations (not graded)", [_t(o) for o in obj.get("observations") or []])
    return "\n".join(lines).rstrip("\n")


def _set_renderer(kind: str, fn: Renderer) -> None:
    _entry(kind).renderer = fn


def render(obj: Dict[str, Any]) -> str:
    """Markdown for a handoff, test report or QA record. The first line is `<!-- daedalus:json kind=<kind>
    sha256=<digest of the JSON> -->` and the last is `<!-- daedalus:render sha256=<digest of the lines between> -->`;
    the object must validate first. Deterministic: the same object gives the same text."""
    kind, _major = parse_schema_id(obj.get("schema") if isinstance(obj, dict) else None)
    entry = _entry(kind)
    if entry.renderer is None:
        renderable = ", ".join(sorted(k for k, e in _REGISTRY.items() if e.renderer is not None))
        raise ArtifactError(E_ARTIFACT_KIND, f"daedalus.{kind} has no Markdown renderer", f"render one of: {renderable}")
    validate_obj(obj, kind)
    body = entry.renderer(obj).strip("\n")
    return (f"<!-- daedalus:json kind={kind} sha256={digest(obj)} -->\n{body}\n"
            f"<!-- daedalus:render sha256={digest_bytes(body.encode('utf-8'))} -->\n")


def write_report(obj: Dict[str, Any], json_path: Union[str, Path], md_path: Union[str, Path]) -> None:
    """Write the JSON and its rendered Markdown: both files or neither (each replaced atomically; when the second
    replace fails the first is put back)."""
    text = render(obj)
    json_file, md_file = Path(json_path), Path(md_path)
    previous = json_file.read_bytes() if json_file.is_file() else None
    temp_json = _write_temp(json_file, _json_text(obj))
    try:
        temp_md = _write_temp(md_file, text)
    except OSError as err:
        os.unlink(str(temp_json))
        raise ArtifactError(E_ARTIFACT_WRITE, f"cannot write {md_file}: {err.strerror or err}",
                            "check the folder exists and is writable; nothing was written") from err
    replaced = False
    try:
        os.replace(str(temp_json), str(json_file))
        replaced = True
        os.replace(str(temp_md), str(md_file))
    except OSError as err:
        for leftover in (temp_json, temp_md):
            try:
                os.unlink(str(leftover))
            except OSError:
                pass
        if replaced:
            try:
                if previous is None:
                    os.unlink(str(json_file))
                else:
                    json_file.write_bytes(previous)
            except OSError:
                pass
        raise ArtifactError(E_ARTIFACT_WRITE, f"cannot write the report: {err.strerror or err}",
                            "check both folders are writable; the previous files were kept") from err


def _split_report(text: str, where: Path) -> Tuple[str, str, str, str]:
    lines = text.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    first = JSON_MARKER_RE.match(lines[0].rstrip("\r")) if lines else None
    last = RENDER_MARKER_RE.match(lines[-1].rstrip("\r")) if len(lines) >= 2 else None
    if first is None or last is None:
        raise ArtifactError(E_REPORT_MARKERS, f"{where} doesn't open with a daedalus:json marker and close with a "
                            "daedalus:render marker", "render it with `artifacts.py render <json>`")
    return first.group(1), first.group(2), "\n".join(lines[1:-1]), last.group(1)


def check_report(md_path: Union[str, Path], json_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Verify a rendered report against its sibling JSON (same name, `.json`): E_REPORT_STALE when the JSON's digest no
    longer matches the marker, E_REPORT_EDITED when the body isn't what a fresh render gives."""
    md_file = Path(md_path)
    kind, claimed, body, body_claim = _split_report(_read_text(md_file), md_file)
    json_file = Path(json_path) if json_path else md_file.with_suffix(".json")
    if not json_file.is_file():
        raise ArtifactError(E_ARTIFACT_READ, f"the JSON next to {md_file} ({json_file}) doesn't exist",
                            "a report is rendered from its JSON; restore the JSON or re-run the command that wrote it")
    doc = _read_json(json_file)
    try:
        actual = digest(doc)
    except ValueError as err:
        raise ArtifactError(E_ARTIFACT_READ, f"{json_file} can't be digested: {err}", "remove NaN and infinity") from err
    if actual != claimed:
        raise ArtifactError(E_REPORT_STALE, f"{json_file} changed after {md_file} was rendered "
                            f"(marker {claimed[:19]}…, JSON {actual[:19]}…)",
                            f"re-render: artifacts.py render {json_file}")
    validate_obj(doc, kind)
    fresh = render(doc)
    fresh_body = fresh.split("\n")[1:-2]
    if digest_bytes(body.encode("utf-8")) != body_claim or "\n".join(fresh_body) != body:
        raise ArtifactError(E_REPORT_EDITED, f"{md_file} was edited by hand (its body differs from a fresh render "
                            "of the JSON)", f"make the change in the JSON and re-render: artifacts.py render {json_file}")
    return {"ok": True, "kind": kind, "digest": actual, "report": str(md_file)}


# ---------- review body agreement (§3.5, AC-6) ----------

FINDING_LINE_RE = re.compile(r"^\*\*(\d+)\. \[(critical|important|consider) · ([a-z_]+)\] .+\*\*$")
FINDING_MARK_RE = re.compile(r"<!-- argus-finding:([^\s>]+) -->")


def _find_body(json_file: Path, body_path: str) -> Path:
    candidates = [json_file.parent / Path(body_path).name, Path(body_path)]
    candidates += [parent / body_path for parent in json_file.resolve().parents]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise ArtifactError(E_ARTIFACT_READ, f"the review body {body_path} (named in {json_file}) wasn't found",
                        "keep the Markdown next to the JSON, or run from the repository root")


def check_review(json_path: Union[str, Path], body_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """A `daedalus.review/1` record against its Markdown body: `body_sha256` matches (else E_REPORT_EDITED), and
    every finding id and severity in the JSON appears in the body's finding lines and markers, and the reverse
    (else E_REVIEW_DISAGREES listing each difference)."""
    json_file = Path(json_path)
    doc = load(json_file, "review")
    body_file = Path(body_path) if body_path else _find_body(json_file, doc["body_path"])
    raw = body_file.read_bytes()
    if digest_bytes(raw) != doc["body_sha256"]:
        raise ArtifactError(E_REPORT_EDITED, f"{body_file} changed after the review record was assembled "
                            f"(body_sha256 {doc['body_sha256'][:19]}…)",
                            "re-run `artifacts.py review-assemble` for the edited body, or restore the body")
    _require_agreement(doc["claim"]["findings"], raw)
    return {"ok": True, "kind": "review", "findings": len(doc["claim"]["findings"]), "body": str(body_file)}


def _require_agreement(findings: List[Dict[str, Any]], raw: bytes) -> None:
    """Every finding id and severity in `findings` appears in the body's finding lines and markers, and the
    reverse; raises E_REVIEW_DISAGREES listing each difference."""
    problems: List[str] = []
    pairs: List[Tuple[str, str]] = []
    pending: Optional[Tuple[str, str]] = None
    for number, line in enumerate(raw.decode("utf-8", "replace").split("\n"), 1):
        text = line.rstrip("\r")
        head = FINDING_LINE_RE.match(text)
        if head:
            if pending is not None:
                problems.append(f"finding {pending[0]} (severity {pending[1]}) has no <!-- argus-finding:… --> marker")
            pending = (head.group(1), head.group(2))
            continue
        for marker in FINDING_MARK_RE.findall(text):
            if pending is None:
                problems.append(f"marker {marker} (line {number}) follows no finding line")
            else:
                pairs.append((marker, pending[1]))
                pending = None
    if pending is not None:
        problems.append(f"finding {pending[0]} (severity {pending[1]}) has no <!-- argus-finding:… --> marker")
    wanted = {f["id"]: f["severity"] for f in findings}
    seen: Dict[str, str] = {}
    for ident, severity in pairs:
        if ident in seen:
            problems.append(f"finding {ident} appears twice in the body")
        seen[ident] = severity
    for ident in sorted(set(wanted) - set(seen)):
        problems.append(f"finding {ident} is in the JSON but not in the body")
    for ident in sorted(set(seen) - set(wanted)):
        problems.append(f"finding {ident} is in the body but not in the JSON")
    for ident in sorted(set(wanted) & set(seen)):
        if wanted[ident] != seen[ident]:
            problems.append(f"finding {ident} is {wanted[ident]} in the JSON but {seen[ident]} in the body")
    if problems:
        raise ArtifactError(E_REVIEW_DISAGREES, f"the review body and its JSON disagree: {'; '.join(problems[:3])}"
                            + (f" (+{len(problems) - 3} more)" if len(problems) > 3 else ""),
                            "fix the body (or the claim) so both list the same findings, then re-assemble",
                            [{"pointer": "", "message": p} for p in problems])


# ---------- role output extraction (§3.5, AC-5) ----------

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^\n]*)$")


def _json_blocks(text: str) -> List[Tuple[int, str]]:
    """(1-based start line, content) of every fenced block whose info string starts with `json`, in order."""
    blocks: List[Tuple[int, str]] = []
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        match = _FENCE_OPEN_RE.match(lines[index].rstrip("\r"))
        if match is None or (match.group(1)[0] == "`" and "`" in match.group(2)):
            index += 1
            continue
        fence, info = match.group(1), match.group(2).strip()
        start, body = index + 1, []
        index += 1
        while index < len(lines):
            closer = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", lines[index].rstrip("\r"))
            if closer and closer.group(1)[0] == fence[0] and len(closer.group(1)) >= len(fence):
                break
            body.append(lines[index])
            index += 1
        index += 1
        if info.lower().startswith("json"):
            blocks.append((start, "\n".join(body)))
    return blocks


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} isn't valid JSON")


def extract(text: str, kind: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The validated JSON of the last fenced `json` block of a role's reply whose `schema` is the current major of
    `kind`; raises RoleOutputError listing every problem. Blocks of other kinds are skipped. A block that mentions
    `daedalus.<kind>/` but isn't valid JSON is an error (it was meant to be the answer).
    `context["runnable"]` and `context["untrusted"]` are `<root>:<name>` lists for test reports; `context["ac"]` is
    the qualified AC list the brief named."""
    _entry(kind)
    major = current_major(kind)
    wanted = f"daedalus.{kind}/{major}"
    seen: List[str] = []
    for start, content in reversed(_json_blocks(text)):
        try:
            doc = json.loads(content, parse_constant=_reject_constant)
        except ValueError as err:
            if f"daedalus.{kind}/" in content:
                raise RoleOutputError(f"the json block at line {start} isn't valid JSON",
                                      [f"line {start}: {err}"]) from err
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("schema"), str):
            continue
        found = doc["schema"]
        match = SCHEMA_ID_RE.match(found)
        if match is None or match.group(1) != kind:
            seen.append(found)
            continue
        if found != wanted:
            raise RoleOutputError(f"the json block at line {start} is {found}, not {wanted}",
                                  [f"/schema: is {found}; this Daedalus reads {wanted}"])
        errors = check_obj(doc, kind, major, context)
        if errors:
            messages = [f"{e['pointer']}: {e['message']}" if e["pointer"] else e["message"] for e in errors]
            raise RoleOutputError(f"the daedalus.{kind} block has {len(messages)} problem(s)", messages)
        return doc
    note = f" (found a block for {', '.join(sorted(set(seen)))})" if seen else ""
    raise RoleOutputError(f"the reply has no fenced json block with schema {wanted}{note}",
                          [f"end the reply with one ```json block whose \"schema\" is \"{wanted}\""],
                          f"ask the role to end its reply with a ```json block whose \"schema\" is \"{wanted}\"")


def _check_names(keys: Any, allow_build: bool) -> List[str]:
    allowed = TEST_CHECK_COMMANDS + (("build",) if allow_build else ())
    return [k for k in (keys or []) if isinstance(k, str) and k.rpartition(":")[2] in allowed]


def _test_report_semantic(obj: Dict[str, Any], context: Optional[Dict[str, Any]]) -> List[str]:
    """What the schema can't say about a test report (plan §3.5): the verdict follows fail > blocked > pass, a failed
    command has a failures[] entry, and the commands the test step owns are reported honestly."""
    errors: List[str] = []
    reported: Dict[str, str] = {}
    commands: List[Tuple[str, Dict[str, Any]]] = []
    for root in obj["roots"]:
        for command in root["commands"]:
            commands.append((root["path"], command))
            reported[f"{root['path']}:{command['name']}"] = command["status"]
    new_failures = [f for f in obj["failures"] if not f["pre_existing"]]
    blocked = [f"{r}:{c['name']}" for r, c in commands if c["status"] == "blocked"]
    expected = "fail" if new_failures else ("blocked" if blocked else "pass")
    if obj["verdict"] != expected:
        why = (f"{len(new_failures)} failure(s) are not pre_existing" if new_failures
               else (f"command {blocked[0]} is blocked" if blocked else "no new failure and no blocked command"))
        errors.append(f"/verdict: is \"{obj['verdict']}\" but {why}, so it must be \"{expected}\" (fail > blocked > pass)")
    named = {f["command"] for f in obj["failures"]}
    for root_path, command in commands:
        if command["status"] == "fail" and command["name"] not in named and f"{root_path}:{command['name']}" not in named:
            errors.append(f"/failures: command {root_path}:{command['name']} failed but no failures[] entry names it "
                          f"(command: \"{command['name']}\")")
    ctx = context or {}
    untrusted = _check_names(ctx.get("untrusted"), allow_build=False)
    runnable = [k for k in _check_names(ctx.get("runnable"), allow_build=True) if k not in untrusted]
    for key in sorted(set(runnable)):
        if key not in reported:
            errors.append(f"/roots: runnable command {key} is missing from commands[]; run it, or report it fail or blocked")
        elif reported[key] == "skipped":
            errors.append(f"/roots: runnable command {key} is reported skipped; run it, or report it blocked with the reason")
    for key in sorted(set(untrusted)):
        if key not in reported:
            errors.append(f"/roots: untrusted command {key} is missing from commands[]; report it blocked")
        elif reported[key] != "blocked":
            errors.append(f"/roots: untrusted command {key} is reported {reported[key]}; it can't run, so report it blocked")
    covered = {row["ac"] for row in obj["ac_coverage"]}
    for ident in ctx.get("ac") or []:
        if isinstance(ident, str) and ident not in covered:
            errors.append(f"/ac_coverage: the brief named {ident} but ac_coverage doesn't list it")
    return errors


# ---------- plans: parse, check, sync, adopt (§3.6, AC-8..AC-10) ----------

def plan_digest(plan: Dict[str, Any]) -> str:
    """The digest of a plan's contract: the canonical plan JSON without prose (no title) and without empty optional
    fields, so prose edits and cosmetic JSON differences don't change it."""
    return digest(planmd.normalize(plan))


def _grammar_error(err: "planmd.PlanGrammarError") -> ArtifactError:
    errors = [{"pointer": f"line {e['line']}" if e.get("line") else "/", "section": str(e.get("section", "")),
               "message": str(e.get("message", ""))} for e in err.errors]
    return ArtifactError(E_PLAN_INVALID, f"the plan's fences are invalid: {_error_line(errors)}",
                         "fix the fenced sections (grammar: skills/feature-planning/SKILL.md); prose outside the fences is free",
                         errors)


def _parse_plan_text(text: str, slug: str) -> Dict[str, Any]:
    if not planmd.has_fences(text):
        raise ArtifactError(E_PLAN_LEGACY, "this plan has no contract fences (a 0.4.0 plan)",
                            "run `artifacts.py adopt <plan.md>` (dry run), then again with --write")
    try:
        plan = planmd.parse(text, slug)
    except planmd.PlanGrammarError as err:
        raise _grammar_error(err) from err
    try:
        validate_obj(plan, "plan")
    except ArtifactError as err:
        raise ArtifactError(E_PLAN_INVALID, f"the plan's fences are not a valid daedalus.plan: {_error_line(err.errors)}",
                            "fix the fenced values", err.errors) from err
    return plan


def load_plan(md_path: Union[str, Path]) -> Tuple[Dict[str, Any], str]:
    """(plan JSON, plan_digest) read from a fenced plan's Markdown. Raises E_PLAN_LEGACY (no fences) or
    E_PLAN_INVALID. The slug is the file's stem."""
    md_file = Path(md_path)
    plan = _parse_plan_text(_read_text(md_file), md_file.stem)
    return plan, plan_digest(plan)


def _diff_sections(left: Dict[str, Any], right: Dict[str, Any]) -> List[str]:
    sections: List[str] = []
    if left.get("slug") != right.get("slug"):
        sections.append("slug")
    for key in ("workflow", "ac", "files", "manual_qa", "tdd_waivers"):
        if left.get(key) != right.get(key):
            sections.append(key)
    mine = {layer["layer"]: layer for layer in left.get("layers", [])}
    theirs = {layer["layer"]: layer for layer in right.get("layers", [])}
    for name in list(mine) + [n for n in theirs if n not in mine]:
        if mine.get(name) != theirs.get(name):
            sections.append(f"tasks:{name}")
    if not [s for s in sections if s.startswith("tasks:")] and list(mine) != list(theirs):
        sections.append("tasks (layer order)")
    return sections


def inspect_plan(md_path: Union[str, Path]) -> Dict[str, Any]:
    """Compare a plan's fences with its sibling JSON. Returns {status: ok|diverged|invalid|legacy, sections,
    errors, plan_digest?}: `sections` names what differs (or what is invalid), `errors` the details."""
    md_file = Path(md_path)
    text = _read_text(md_file)
    if not planmd.has_fences(text):
        return {"status": "legacy", "sections": [], "errors": []}
    try:
        plan = _parse_plan_text(text, md_file.stem)
    except ArtifactError as err:
        return {"status": "invalid", "sections": ["markdown"], "errors": err.errors or [{"message": err.message}]}
    json_file = md_file.with_suffix(".json")
    if not json_file.is_file():
        return {"status": "invalid", "sections": ["json"], "plan_digest": plan_digest(plan),
                "errors": [{"pointer": str(json_file), "message": "the sibling JSON doesn't exist"}]}
    try:
        doc = load(json_file, "plan")
    except ArtifactError as err:
        return {"status": "invalid", "sections": ["json"], "plan_digest": plan_digest(plan),
                "errors": err.errors or [{"pointer": str(json_file), "message": err.message}]}
    sections = _diff_sections(planmd.normalize(plan), planmd.normalize(doc))
    if sections:
        return {"status": "diverged", "sections": sections, "errors": [], "plan_digest": plan_digest(plan),
                "json_digest": plan_digest(doc)}
    return {"status": "ok", "sections": [], "errors": [], "plan_digest": plan_digest(plan)}


def check_plan(md_path: Union[str, Path]) -> CheckResult:
    """Compare a plan's fences with its sibling JSON: ok | diverged | invalid | legacy; `sections` names what
    differs (diverged) or what is invalid."""
    found = inspect_plan(md_path)
    return CheckResult(found["status"], list(found["sections"]))


def sync_plan(md_path: Union[str, Path], source: str, repo: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Resolve a plan/JSON divergence. `source="md"` rewrites the JSON from the fences; `source="json"` rewrites only
    the fenced sections of the Markdown from the JSON (prose untouched). The file about to be replaced is first
    copied under `.workflow/backups/<UTC ts>/`. Returns {from, old_plan_digest, new_plan_digest, changed, backup}."""
    from . import migrate

    if source not in ("md", "json"):
        raise ArtifactError(E_PLAN_SYNC, f"--from must be md or json, not {source!r}", "choose the side that is right")
    md_file = Path(md_path)
    json_file = md_file.with_suffix(".json")
    root = _repo_root(md_file, repo)
    text = _read_text(md_file)
    if source == "md":
        plan = _parse_plan_text(text, md_file.stem)
        old = None
        if json_file.is_file():
            try:
                old = plan_digest(_read_json(json_file))
            except (ArtifactError, ValueError, KeyError, TypeError, AttributeError):
                old = None
        folder = migrate.backup(root, [json_file])
        _atomic_write(json_file, _json_text(plan))
        validate_obj(load(json_file, "plan"), "plan")
        return {"from": "md", "old_plan_digest": old, "new_plan_digest": plan_digest(plan),
                "changed": ["json"], "backup": str(folder) if folder else None}
    doc = load(json_file, "plan")
    try:
        before = planmd.parse(text, md_file.stem)
        old = plan_digest(before)
    except planmd.PlanGrammarError:
        old = None
    if not planmd.has_fences(text):
        raise ArtifactError(E_PLAN_LEGACY, f"{md_file} has no contract fences, so there is nothing to rewrite",
                            "run `artifacts.py adopt` on it first")
    try:
        new_text, changed = planmd.write(text, doc)
        after = planmd.parse(new_text, md_file.stem)
    except planmd.PlanGrammarError as err:
        raise _grammar_error(err) from err
    except ValueError as err:
        raise ArtifactError(E_PLAN_SYNC, f"the JSON can't be written in the fence grammar: {err}", "fix the JSON") from err
    if planmd.normalize(after) != planmd.normalize(doc):
        raise ArtifactError(E_PLAN_SYNC, "the JSON doesn't read back the same from the fences (a value the grammar "
                            "can't hold, such as a line break in a title)", "fix the JSON value, or sync from md")
    validate_obj(after, "plan")
    folder = migrate.backup(root, [md_file]) if changed else None
    if changed:
        _atomic_write(md_file, new_text)
    return {"from": "json", "old_plan_digest": old, "new_plan_digest": plan_digest(after), "changed": changed,
            "backup": str(folder) if folder else None}


def adopt_plan(md_path: Union[str, Path], write: bool = False, repo: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Adopt a 0.4.0 plan (dry run unless `write`). Raises E_ADOPT_AMBIGUOUS, listing each unmapped line, and writes
    nothing, when the plan can't be read completely. With `write`, the Markdown and the sibling JSON are backed up
    under `.workflow/backups/<UTC ts>/`, then replaced, and the result is checked."""
    from . import migrate

    md_file = Path(md_path)
    text = _read_text(md_file)
    if planmd.has_fences(text):
        return {"adopted": False, "reason": "the plan already has contract fences; use `check` and `sync`",
                "dry_run": not write, "wrote": False}
    result = planadopt.adopt_text(text, md_file.stem)
    if result.ambiguities or result.plan is None or result.text is None:
        errors = [{"code": E_ADOPT_AMBIGUOUS, "pointer": f"line {a['line']}" if a["line"] else "/",
                   "line": str(a["line"]), "message": a["message"]} for a in result.ambiguities]
        raise ArtifactError(E_ADOPT_AMBIGUOUS, f"{len(errors)} thing(s) in {md_file.name} can't be mapped; nothing "
                            f"was written: {_error_line(errors, 3)}",
                            "fix those lines (or write the fences by hand: skills/feature-planning/SKILL.md), then adopt again",
                            errors)
    plan = result.plan
    problems = check_obj(plan, "plan")
    if problems:
        errors = [{"code": E_ADOPT_AMBIGUOUS, "pointer": p["pointer"], "line": "0", "message": p["message"]} for p in problems]
        raise ArtifactError(E_ADOPT_AMBIGUOUS, f"the adopted plan isn't a valid daedalus.plan: {_error_line(errors, 3)}",
                            "fix the plan text, then adopt again", errors)
    report: Dict[str, Any] = {"adopted": True, "dry_run": not write, "wrote": False, "slug": md_file.stem,
                              "plan_digest": plan_digest(plan), "sections": result.sections,
                              "ac": len(plan["ac"]["items"]), "layers": [layer["layer"] for layer in plan["layers"]],
                              "tasks": sum(len(layer["tasks"]) for layer in plan["layers"]),
                              "json_path": str(md_file.with_suffix(".json")), "backup": None}
    if not write:
        return report
    json_file = md_file.with_suffix(".json")
    folder = migrate.backup(_repo_root(md_file, repo), [md_file, json_file])
    _atomic_write(md_file, result.text)
    _atomic_write(json_file, _json_text(plan))
    checked = inspect_plan(md_file)
    if checked["status"] != "ok":
        raise ArtifactError(E_PLAN_SYNC, f"the adopted plan doesn't check out ({checked['status']}: "
                            f"{', '.join(checked['sections'])})", f"restore from {folder} and report this as a bug")
    report.update({"wrote": True, "backup": str(folder) if folder else None})
    return report


def check_path(path: Union[str, Path], json_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """`artifacts.py check`: a rendered report (E_REPORT_STALE / E_REPORT_EDITED), a review record (body agreement), or
    a plan (ok / E_ARTIFACT_DIVERGED / E_PLAN_INVALID / E_PLAN_LEGACY). Returns the ok report; raises ArtifactError."""
    target = Path(path)
    if target.suffix == ".json":
        doc = _read_json(target)
        kind, _major = parse_schema_id(doc.get("schema") if isinstance(doc, dict) else None)
        if kind == "review":
            return check_review(target)
        sibling = target.with_suffix(".md")
        if kind == "plan":
            return check_path(sibling)
        if _entry(kind).renderer is not None and sibling.is_file():
            return check_report(sibling, target)
        load(target, kind)
        return {"ok": True, "kind": kind, "digest": digest(doc)}
    text = _read_text(target)
    tail = text.rstrip("\n").rsplit("\n", 1)[-1].rstrip("\r")
    if JSON_MARKER_RE.match(text.split("\n", 1)[0].rstrip("\r")) or RENDER_MARKER_RE.match(tail) \
            or "<!-- daedalus:json kind=" in text:
        return check_report(target, json_path)       # a report, possibly with a marker damaged: E_REPORT_MARKERS
    if not planmd.has_fences(text):
        sibling = target.with_suffix(".json")
        if sibling.is_file() and isinstance(_read_json(sibling), dict) and _read_json(sibling).get("schema", "").startswith("daedalus.review/"):
            return check_review(sibling, target)
        raise ArtifactError(E_PLAN_LEGACY, f"{target} has no contract fences and no report markers",
                            "for a 0.4.0 plan run `artifacts.py adopt <plan.md>`")
    found = inspect_plan(target)
    if found["status"] == "ok":
        return {"ok": True, "kind": "plan", "plan_digest": found["plan_digest"]}
    if found["status"] == "diverged":
        errors = [{"pointer": s, "message": f"section `{s}` differs between the Markdown fences and the JSON"} for s in found["sections"]]
        raise ArtifactError(E_ARTIFACT_DIVERGED, f"{target.name} and its JSON disagree in: {', '.join(found['sections'])}",
                            f"decide which side is right: artifacts.py sync {target} --from md|json", errors)
    raise ArtifactError(E_PLAN_INVALID, f"{target.name} or its JSON is invalid: {_error_line(found['errors'])}",
                        "fix the listed problem, or run `artifacts.py sync <plan.md> --from md` when the Markdown is right",
                        found["errors"])


# ---------- review and QA assembly (§3.7, AC-6, AC-7) ----------

E_BUNDLE = "E_BUNDLE"
E_QA_INPUT = "E_QA_INPUT"
E_QA_EXISTS = "E_QA_EXISTS"
BUNDLE_SCOPES = ("head", "working-tree")
QA_RUN_RE = re.compile(r"^(?P<slug>.+)-qa-(?P<run>[0-9]+)\.(?:json|md)$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def read_block(path: Union[str, Path], kind: str) -> Dict[str, Any]:
    """A role's block from a file: either the bare JSON object, or a whole reply whose last fenced `json` block is
    the answer. Validated like `extract` (RoleOutputError with the error list)."""
    text = _read_text(path)
    try:
        json.loads(text, parse_constant=_reject_constant)
    except ValueError:
        return extract(text, kind)
    return extract("```json\n" + text.strip("\n") + "\n```", kind)


def _posix_relative(path: Path, root: Path) -> str:
    try:
        return Path(os.path.realpath(str(path))).relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def read_bundle(bundle: Union[str, Path]) -> Dict[str, Any]:
    """The machine-written facts of an Argus bundle (`bundle.json`, from a bundle folder or the file itself)."""
    target = Path(bundle)
    if target.is_dir():
        target = target / "bundle.json"
    data = _read_json(target)
    problems: List[str] = []
    if not isinstance(data, dict):
        raise ArtifactError(E_BUNDLE, f"{target} isn't a JSON object", "rebuild the bundle with argus-bundle.sh")
    for key in ("repository", "head_sha", "scope", "review_id"):
        if not isinstance(data.get(key), str) or not data[key]:
            problems.append(f"{key} is missing or not a string")
    for key in ("branch", "base_ref", "base_sha", "merge_base"):
        if key not in data or not (data[key] is None or isinstance(data[key], str)):
            problems.append(f"{key} is missing (a string or null)")
    if data.get("scope") not in BUNDLE_SCOPES:
        problems.append(f"scope is {data.get('scope')!r}, expected head or working-tree")
    held = data.get("fingerprint")
    if not (isinstance(held, dict) and isinstance(held.get("overall"), str) and DIGEST_RE.match(held["overall"])
            and isinstance(held.get("roots"), dict)):
        problems.append("fingerprint must be {overall: sha256:…, roots: {…}}")
    if problems:
        raise ArtifactError(E_BUNDLE, f"{target} isn't a valid bundle record: {'; '.join(problems)}",
                            "rebuild the bundle with argus-bundle.sh (0.5.0 or later)",
                            [{"pointer": "", "message": p} for p in problems])
    return data


def review_assemble(bundle: Union[str, Path], findings: Union[str, Path], body: Union[str, Path],
                    out: Optional[Union[str, Path]] = None, repo: Optional[Union[str, Path]] = None,
                    plan: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Write `docs/reviews/<name>.json` (`daedalus.review/1`) next to the Markdown body: the bundle's facts, the
    reviewer's `review-findings` claim and the body's digest. The model never copies a digest (PF-5). Raises
    E_REVIEW_DISAGREES (nothing written) when the body's finding lines and markers don't match the claim."""
    facts = read_bundle(bundle)
    claim = read_block(findings, "review-findings")
    body_file = Path(body)
    try:
        raw = body_file.read_bytes()
    except OSError as err:
        raise ArtifactError(E_ARTIFACT_READ, f"cannot read the review body {body_file}: {err.strerror or err}",
                            "pass the Markdown body the reviewer wrote") from err
    _require_agreement(claim["findings"], raw)
    root = _repo_root(body_file, repo)
    record: Dict[str, Any] = {
        "schema": "daedalus.review/1", "review_id": facts["review_id"], "repo": facts["repository"],
        "branch": facts["branch"], "head_sha": facts["head_sha"], "base_ref": facts["base_ref"],
        "base_sha": facts["base_sha"], "merge_base": facts["merge_base"], "scope": facts["scope"],
        "source_fingerprint": {"overall": facts["fingerprint"]["overall"], "roots": dict(facts["fingerprint"]["roots"])},
        "claim": claim, "body_path": _posix_relative(body_file, root), "body_sha256": digest_bytes(raw),
    }
    if plan is not None:
        try:
            _loaded, plan_hash = load_plan(plan)
            record["plan_ref"] = {"path": _posix_relative(Path(plan), root), "plan_digest": plan_hash}
        except ArtifactError as err:
            if err.code != E_PLAN_LEGACY:
                raise
    validate_obj(record, "review")
    target = Path(out) if out else body_file.with_suffix(".json")
    _atomic_write(target, _json_text(record))
    checked = check_review(target, body_file)
    return {"ok": True, "json": str(target), "review_id": record["review_id"], "scope": record["scope"],
            "source_fingerprint": record["source_fingerprint"], "body_sha256": record["body_sha256"],
            "findings": checked["findings"]}


def qa_verdict(cases: List[Dict[str, Any]]) -> str:
    """The QA verdict is computed, never copied: FAIL if any case fails, else BLOCKED if any is blocked, else PASS."""
    verdicts = {case.get("verdict") for case in cases}
    return "FAIL" if "FAIL" in verdicts else ("BLOCKED" if "BLOCKED" in verdicts else "PASS")


def _next_qa_run(folder: Path, slug: str) -> int:
    highest = 0
    if folder.is_dir():
        for entry in folder.iterdir():
            match = QA_RUN_RE.match(entry.name)
            if match and match.group("slug") == slug:
                highest = max(highest, int(match.group("run")))
    return highest + 1


def qa_assemble(cases: Union[str, Path], slug: str, repo: Optional[Union[str, Path]] = None,
                run: Optional[int] = None, plan: Optional[Union[str, Path]] = None, base_url_kind: str = "none",
                auth_mode: str = "none", design_reference: Optional[str] = None,
                out_dir: Optional[Union[str, Path]] = None, ts: Optional[str] = None,
                roots: Optional[List[str]] = None) -> Dict[str, Any]:
    """Build `docs/qa/<slug>-qa-N.json` (`daedalus.qa/1`) from the tester's `qa-cases` block plus the facts this
    function collects (commit, dirty flag, source fingerprint, UTC time) and the caller's (base-URL kind, auth mode,
    design reference); render `docs/qa/<slug>-qa-N.md` from it (AC-4, the manual-qa template's layout). `dirty` means
    the working tree's fingerprint differs from HEAD's. An existing run is never overwritten (E_QA_EXISTS)."""
    from . import fingerprint, gitutil

    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise ArtifactError(E_QA_INPUT, f"{slug!r} isn't a plan slug", "use the plan file's stem, e.g. user-profile")
    block = read_block(cases, "qa-cases")
    if not block["cases"]:
        raise ArtifactError(E_QA_INPUT, "the qa-cases block has no cases", "the tester must report at least one case "
                            "(BLOCKED with the reason when nothing could run)")
    try:
        top = gitutil.toplevel(repo or ".")
    except gitutil.GitError as err:
        raise ArtifactError(E_QA_INPUT, f"{repo or '.'} isn't inside a git repository: {err.message}",
                            "run it from the repository, or pass --repo") from err
    now = fingerprint.source(top, roots)
    try:
        commit = gitutil.run_ex(top, "rev-parse", "--verify", "HEAD", clean_env=True).decode().strip()
        dirty = fingerprint.source(top, roots, rev="HEAD").overall != now.overall
    except gitutil.GitError:
        commit, dirty = "none", True
    folder = Path(out_dir) if out_dir else top / "docs" / "qa"
    number = run if run is not None else _next_qa_run(folder, slug)
    if number < 1:
        raise ArtifactError(E_QA_INPUT, f"run {number} isn't a positive integer", "use --run 1 or higher")
    json_file, md_file = folder / f"{slug}-qa-{number}.json", folder / f"{slug}-qa-{number}.md"
    if json_file.exists() or md_file.exists():
        raise ArtifactError(E_QA_EXISTS, f"{json_file.name} or its report already exists", "omit --run to take the next number")
    record: Dict[str, Any] = {
        "schema": "daedalus.qa/1", "slug": slug, "run": number, "commit": commit, "dirty": dirty,
        "source_fingerprint": {"overall": now.overall, "roots": dict(now.roots)},
        "ts": ts or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "base_url_kind": base_url_kind, "auth_mode": auth_mode, "design_reference": design_reference or None,
        "verdict": qa_verdict(block["cases"]), "cases": block["cases"],
    }
    for key in ("blocked", "mockup_comparison", "observations"):
        if block.get(key):
            record[key] = block[key]
    if plan is not None:
        try:
            _loaded, plan_hash = load_plan(plan)
            record["plan_ref"] = {"path": _posix_relative(Path(plan), top), "plan_digest": plan_hash}
        except ArtifactError as err:
            if err.code != E_PLAN_LEGACY:
                raise
    validate_obj(record, "qa")
    write_report(record, json_file, md_file)
    return {"ok": True, "json": str(json_file), "md": str(md_file), "verdict": record["verdict"], "run": number,
            "digest": digest(record), "commit": commit, "dirty": dirty, "source_fingerprint": record["source_fingerprint"]}


# The shipped kinds, current major 1 (registered last so the functions above exist)
for _kind in SHIPPED_KINDS:
    register_kind(_kind, 1, f"{_kind}.schema.json")

# Markdown renderers (T6) and the test-report semantic check (T7)
register_kind("handoff", 1, "handoff.schema.json", _render_handoff)
register_kind("test-report", 1, "test-report.schema.json", _render_test_report)
register_kind("qa", 1, "qa.schema.json", _render_qa)
register_semantic("test-report", _test_report_semantic)
