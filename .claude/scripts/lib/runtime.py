"""Workflow runtime: attempts, drift, reconciliation, gates and CLI (daedalus-hardening-p1c §3.6–3.11).

Keeps workflow.py thin. Consumes P1a (wfconfig, trust) and P1b (artifacts, fingerprint, evidence, migrate).
"""
from __future__ import annotations

import argparse
import copy
import gzip
import json
import os
import secrets
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from . import artifacts, evidence, fingerprint, gitutil, journal, machine, migrate, state, trust, wfconfig
from .version import DAEDALUS_VERSION

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REJECTED, EXIT_INTEGRITY = 0, 1, 2, 3, 4

# PF-8 plus sync backups: plan digests bind docs/plans; profile/commands digests bind config;
# .workflow/backups is written by artifacts.sync_plan and must not look like source drift.
DRIFT_EXCLUSIONS = ("docs/plans/**", ".workflow/profile.json", ".workflow/backups/**")
CHECKPOINT_CAP = 50 * 1024 * 1024
ROLE_BY_STEP = {
    "test": "test-runner",
    "review": "argus",
    "scan": "argus",
    "qa": "qa-tester",
}

_KINDS_READY = False


class RuntimeError_(Exception):
    """Runtime refusal or integrity error (`{code, message, fix}`)."""

    def __init__(self, code: str, message: str, fix: str, exit_code: int = EXIT_REJECTED,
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


# Avoid clashing with builtin RuntimeError in type hints elsewhere
RuntimeErr = RuntimeError_


def ensure_run_kinds() -> None:
    """Register run-manifest, run-state, event, usage (idempotent)."""
    global _KINDS_READY
    if _KINDS_READY and "run-manifest" in artifacts.kinds():
        return
    for kind in ("run-manifest", "run-state", "event", "usage"):
        if kind not in artifacts.kinds() or artifacts.current_major(kind) < 1:
            artifacts.register_kind(kind, 1, f"{kind}.schema.json")
    _KINDS_READY = True


def register_synthetic_v2() -> None:
    """Test-only: register run-manifest/2 + upgrader so N-1 migration is exercisable (AC-8)."""
    ensure_run_kinds()
    schema2 = Path(__file__).resolve().parents[3] / "scripts" / "fixtures" / "state" / "run-manifest.2.schema.json"
    if not schema2.is_file():
        # Inline minimal schema path under skills if fixture missing at import time in odd layouts
        schema2 = artifacts.schema_dir() / "run-manifest.schema.json"
    artifacts.register_kind("run-manifest", 2, schema2 if schema2.is_file() else "run-manifest.schema.json")

    def upgrade(doc: Dict[str, Any]) -> Dict[str, Any]:
        out = copy.deepcopy(doc)
        out["schema"] = "daedalus.run-manifest/2"
        out["format_note"] = "migrated-from-1"
        return out

    migrate.register("run-manifest", 1, upgrade)


def _noninteractive() -> bool:
    return os.environ.get("DAEDALUS_NONINTERACTIVE", "").strip() in ("1", "true", "yes")


def _utc_iso(now: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))


def _repo(path: Optional[Union[str, Path]] = None) -> Path:
    start = Path(path) if path else Path.cwd()
    try:
        return gitutil.toplevel(start)
    except gitutil.GitError as err:
        raise RuntimeErr("E_REPO_ID", f"not inside a git repository: {err.message}",
                         "run inside a git work tree") from err


def _raise_from(err: Exception) -> None:
    if isinstance(err, (RuntimeErr, state.StateError, journal.JournalError, machine.TransitionError,
                        artifacts.ArtifactError, wfconfig.ConfigError)):
        if isinstance(err, artifacts.ArtifactError):
            raise RuntimeErr(err.code, err.message, err.fix,
                             EXIT_INTEGRITY if err.code.startswith("E_JOURNAL") else EXIT_REJECTED) from err
        if isinstance(err, journal.JournalError):
            raise RuntimeErr(err.code, err.message, err.fix, err.exit_code) from err
        if isinstance(err, state.StateError):
            raise RuntimeErr(err.code, err.message, err.fix, err.exit_code, err.extra) from err
        if isinstance(err, machine.TransitionError):
            raise RuntimeErr(err.code, err.message, err.fix) from err
        if isinstance(err, wfconfig.ConfigError):
            raise RuntimeErr(err.code, err.message, err.fix) from err
        raise
    raise RuntimeErr("E_INTERNAL", str(err), "report this as a Daedalus bug") from err


def _plan_set_digest(digests: Sequence[str]) -> str:
    return artifacts.digest(sorted(digests))


def _head_sha(repo: Path) -> Optional[str]:
    try:
        return gitutil.run(repo, "rev-parse", "HEAD").decode("utf-8", "replace").strip() or None
    except gitutil.GitError:
        return None


def _fp_plain(fp: fingerprint.Fingerprint) -> Dict[str, Any]:
    return {"overall": fp.overall, "roots": dict(fp.roots)}


def _load_plan_checked(plan_path: Path) -> Tuple[Dict[str, Any], str]:
    check = artifacts.check_plan(plan_path)
    if check.status == "legacy":
        raise RuntimeErr(artifacts.E_PLAN_LEGACY, f"{plan_path} has no contract fences",
                         "run `artifacts.py adopt --write` after confirming the dry-run")
    if check.status == "diverged":
        raise RuntimeErr(artifacts.E_ARTIFACT_DIVERGED,
                         f"{plan_path} Markdown and JSON disagree ({', '.join(check.sections)})",
                         "run `artifacts.py sync --source md|json`")
    if check.status == "invalid":
        raise RuntimeErr(artifacts.E_PLAN_INVALID, f"{plan_path} failed plan checks",
                         "fix the plan fences, then retry")
    return artifacts.load_plan(plan_path)


def _layer_order(plan: Dict[str, Any]) -> List[str]:
    """Plan order: data → api/worker → ui → infra, with lib and cli before their consumers (§3.5)."""
    order = ["data", "lib", "cli", "api", "worker", "ui", "infra"]
    found: List[str] = []
    layers = plan.get("layers") or []
    names = [L.get("layer") if isinstance(L, dict) else L for L in layers] if isinstance(layers, list) else []
    for name in order:
        if name in names and name not in found:
            found.append(name)
    for name in names:
        if name and name not in found:
            found.append(str(name))
    return found or ["lib"]


def _ui_required(plan: Dict[str, Any], profile: Optional[Dict[str, Any]]) -> bool:
    mqa = plan.get("manual_qa") or {}
    if isinstance(mqa, dict) and mqa.get("applicable") is False:
        return False
    if profile and isinstance(profile.get("roots"), list):
        return any((r.get("ui") or {}).get("present") for r in profile["roots"] if isinstance(r, dict))
    ac = plan.get("acceptance_criteria") or plan.get("ac") or {}
    return False


def _profile(repo: Path) -> Optional[Dict[str, Any]]:
    path = repo / ".workflow" / "profile.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _ttl(resolved: Any) -> int:
    try:
        return int(resolved.get("runtime.lease_ttl_minutes"))
    except (KeyError, TypeError, ValueError):
        return 30


def _assert_lease(manifest: Dict[str, Any], token: Optional[str], ttl: int, **kwargs: Any) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    try:
        return state.assert_lease(manifest, token, ttl, **kwargs)
    except state.StateError as err:
        raise RuntimeErr(err.code, err.message, err.fix, err.exit_code, err.extra) from err


# ---------- kind registration at import ----------
ensure_run_kinds()


# ---------- core helpers on a locked run ----------

def _open_journal(run_dir: Path, run_id: str) -> Tuple[journal.Journal, Optional[Dict[str, Any]]]:
    j = journal.Journal(run_dir / journal.EVENTS_NAME, run_id)
    repaired = j.open_and_verify(repair_torn=True)
    return j, repaired


def _sync_state_from_journal(run_dir: Path, j: journal.Journal, state_doc: Dict[str, Any]) -> Dict[str, Any]:
    last = j.last_seq
    if state_doc.get("seq", 0) < last:
        rebuilt = j.replay(state.initial_state(state_doc["run_id"], state_doc.get("tier") or "standard",
                                               list(state_doc.get("layers") or []),
                                               bool(state_doc.get("ui_required"))), machine.reduce_event)
        # Prefer replaying from empty-ish then overlay layers from current
        rebuilt = j.replay({
            "schema": "daedalus.run-state/1",
            "run_id": state_doc["run_id"],
            "seq": 0,
            "phase": "planned",
            "tier": state_doc.get("tier") or "standard",
            "steps": {},
            "round": 0,
            "pending_decision": None,
            "last_post_fingerprint": None,
            "return_to": None,
            "blocked": [],
            "out_of_scope_pending": [],
            "ac_deferred": [],
            "layers": list(state_doc.get("layers") or []),
            "ui_required": bool(state_doc.get("ui_required")),
            "evidence_ids": [],
            "invalidated_evidence": [],
            "external_intents": [],
        }, machine.reduce_event)
        state.write_state(run_dir, rebuilt, crash_before_rename="", crash_after_rename="")
        return rebuilt
    if state_doc.get("seq", 0) > last:
        rebuilt = j.replay({
            "schema": "daedalus.run-state/1",
            "run_id": state_doc["run_id"],
            "seq": 0,
            "phase": "planned",
            "tier": state_doc.get("tier") or "standard",
            "steps": {},
            "round": 0,
            "pending_decision": None,
            "last_post_fingerprint": None,
            "return_to": None,
            "blocked": [],
            "out_of_scope_pending": [],
            "ac_deferred": [],
            "layers": list(state_doc.get("layers") or []),
            "ui_required": bool(state_doc.get("ui_required")),
            "evidence_ids": [],
            "invalidated_evidence": [],
            "external_intents": [],
        }, machine.reduce_event)
        # journal state_rebuilt via caller
        state.write_state(run_dir, rebuilt, crash_before_rename="", crash_after_rename="")
        return rebuilt
    return state_doc


def _append_and_snapshot(
    run_dir: Path,
    manifest: Dict[str, Any],
    state_doc: Dict[str, Any],
    j: journal.Journal,
    events: List[Dict[str, Any]],
    *,
    heartbeat: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    for event in events:
        j.append(event)
        state_doc = machine.reduce_event(state_doc, event)
    state.write_state(run_dir, state_doc)
    if heartbeat:
        manifest = state.write_manifest(run_dir, manifest, heartbeat=True)
    return manifest, state_doc


def _new_event(j: journal.Journal, run_id: str, etype: str, data: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
    return journal.build_event(
        run_id=run_id,
        seq=j.last_seq + 1,
        event_type=etype,
        data=data,
        prev_digest=j.last_line_digest,
        **kwargs,
    )


# ---------- init ----------

def cmd_init(repo: Path, plan_path: Path, *, tier: Optional[str] = None, sets: Optional[List[str]] = None,
             idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    ensure_run_kinds()
    options = wfconfig.parse_set_options(sets or [])
    resolved = wfconfig.resolve(repo, None, options or None)
    if str(resolved.get("tdd.mode")) != "off":
        raise RuntimeErr(machine.E_UNSUPPORTED_IN_VERSION, "tdd.mode other than off is unsupported in 0.5.0",
                         "set tdd.mode=off until P3")
    active = state.non_terminal_runs(repo)
    for run_dir, man, st in active:
        if not state.lease_is_stale(man.get("lease") or {}, _ttl(resolved)):
            raise RuntimeErr(state.E_RUN_ACTIVE, f"non-terminal run {run_dir.name} has a live lease",
                             "use --resume or cancel the existing run")
    plan, plan_digest = _load_plan_checked(plan_path)
    workflow = plan.get("workflow") or {}
    declared = tier or workflow.get("tier") or "auto"
    security = workflow.get("security")
    try:
        resolved_tier = machine.resolve_tier(declared if declared != "auto" else "auto", security)
    except machine.TransitionError as err:
        raise RuntimeErr(err.code, err.message, err.fix) from err
    # Security: critical metadata raises tier
    if str(workflow.get("security") or "").lower() == "critical" or (
            isinstance(plan.get("metadata"), dict) and "critical" in str(plan["metadata"]).lower()):
        # also honor plan header Security: critical via workflow.security after adopt
        pass
    # Plan overview often carries Security in YAML-ish bullets; workflow.security is canonical after fences.
    if not security:
        # PF-9 / plan Security line: check type field
        if str(workflow.get("type") or "feature") != "feature":
            raise RuntimeErr(machine.E_UNSUPPORTED_IN_VERSION,
                             f"run type {workflow.get('type')!r} is unsupported in 0.5.0",
                             "use type feature until P3")
    else:
        resolved_tier = machine.resolve_tier(declared if declared != "auto" else "standard", security)

    layers = _layer_order(plan)
    profile = _profile(repo)
    ui_required = _ui_required(plan, profile)
    cmd_records = trust.effective_commands(repo, profile, resolved)
    commands_digest = trust.commands_digest(cmd_records)
    policy_digest = resolved.policy_digest()
    slug = plan.get("slug") or plan_path.stem
    run_id = state.new_run_id(slug)
    run_dir = state.runs_root(repo) / run_id
    # Ignore runs/ and backups/ before the baseline fingerprint so later sync_plan backups
    # don't rewrite .workflow/.gitignore into unexplained source drift (PF-8).
    state.ensure_runs_ignored(repo)
    migrate.ensure_backups_ignored(repo)
    fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
    state.create_run_dirs(run_dir)

    lease = state.make_lease()
    plan_rel = os.path.relpath(str(plan_path), str(repo))
    json_side = plan_path.with_suffix(plan_path.suffix + ".json")
    if not json_side.is_file():
        json_side = plan_path.with_suffix(".json")
    manifest = {
        "schema": "daedalus.run-manifest/1",
        "run_id": run_id,
        "daedalus_version": DAEDALUS_VERSION,
        "formats": {"run-manifest": 1, "run-state": 1, "event": 1, "usage": 1},
        "plans": [{
            "path": plan_rel.replace("\\", "/"),
            "json_path": os.path.relpath(str(json_side), str(repo)).replace("\\", "/") if json_side.is_file() else None,
            "plan_digest": plan_digest,
            "slug": slug,
        }],
        "plan_set_digest": _plan_set_digest([plan_digest]),
        "policy_digest": policy_digest,
        "commands_digest": commands_digest,
        "tier": resolved_tier,
        "type": "feature",
        "isolation": "none",
        "base_revision": {"head_sha": _head_sha(repo), "fingerprint": _fp_plain(fp)},
        "repo": {"path": str(repo), "identity": {}},
        "lease": lease,
        "created_at": _utc_iso(),
        "idempotency": {},
    }
    ident = trust.repo_identity(repo)
    manifest["repo"]["identity"] = {
        "root": getattr(ident, "root", str(repo)),
        "id": getattr(ident, "id", None),
        "remote": getattr(ident, "remote", None),
        "bare": getattr(ident, "bare", False),
    }
    state_doc = state.initial_state(run_id, resolved_tier, layers, ui_required)
    usage = state.initial_usage(run_id)
    state.write_usage(run_dir, usage)
    state.write_manifest(run_dir, manifest, heartbeat=True)
    state.write_state(run_dir, state_doc, crash_before_rename="", crash_after_rename="")

    j = journal.Journal(run_dir / journal.EVENTS_NAME, run_id)
    j.open_and_verify()
    ev = _new_event(j, run_id, "run_initialized", {
        "tier": resolved_tier,
        "type": "feature",
        "plan_set_digest": manifest["plan_set_digest"],
        "policy_digest": policy_digest,
        "commands_digest": commands_digest,
        "layers": layers,
        "plan_count": 1,
    }, idempotency_key=idempotency_key)
    taken = _new_event(j, run_id, "lease_taken", {
        "reason": "init", "host": lease["host"], "host_pid": lease["host_pid"],
    })
    # fix seq/prev for second event
    j.append(ev)
    taken = journal.build_event(
        run_id=run_id, seq=j.last_seq + 1, event_type="lease_taken",
        data={"reason": "init", "host": lease["host"], "host_pid": lease["host_pid"]},
        prev_digest=j.last_line_digest,
    )
    j.append(taken)
    state_doc = machine.reduce_event(machine.reduce_event(state_doc, ev), taken)
    state_doc["last_post_fingerprint"] = _fp_plain(fp)
    state.write_state(run_dir, state_doc, crash_before_rename="", crash_after_rename="")
    return {"ok": True, "run_id": run_id, "lease": lease["token"], "tier": resolved_tier,
            "phase": state_doc["phase"], "layers": layers, "path": str(run_dir)}


# ---------- admit / start / finish / fail / block ----------

def _scope_for_step(step_id: str, plans: List[Dict[str, Any]], profile: Optional[Dict[str, Any]]) -> List[str]:
    if step_id in ("review", "scan", "qa", "approve"):
        return []
    patterns: List[str] = []
    if profile:
        for root in profile.get("roots") or []:
            pats = ((root.get("test") or {}).get("patterns")) or []
            patterns.extend(pats)
    if step_id == "test":
        return patterns or ["**/test_*.py", "**/*_test.go", "**/*.test.ts"]
    if step_id.startswith("implement:"):
        layer = step_id.split(":", 1)[1]
        files: List[str] = []
        for plan in plans:
            tasks = plan.get("tasks") or {}
            layer_tasks = tasks.get(layer) if isinstance(tasks, dict) else None
            if isinstance(layer_tasks, list):
                for task in layer_tasks:
                    files.extend(task.get("files") or [])
                    files.extend(task.get("writes") or [])
            plan_files = plan.get("files") or {}
            if isinstance(plan_files, dict):
                for group in plan_files.values() if not isinstance(plan_files.get("modify"), list) else []:
                    pass
                for key in ("modify", "create", "delete"):
                    for item in plan_files.get(key) or []:
                        if isinstance(item, str):
                            files.append(item)
                        elif isinstance(item, dict) and item.get("path"):
                            files.append(item["path"])
        return list(dict.fromkeys(files + patterns))
    return patterns


def _write_checkpoint(run_dir: Path, step_id: str, attempt: int, fp: fingerprint.Fingerprint,
                      scope: List[str], repo: Path) -> Tuple[str, bool]:
    """Write checkpoint metadata + entries gzip; copy in-scope files up to cap. Returns (relpath, fit_cap)."""
    name = f"{step_id.replace(':', '_')}.{attempt}"
    meta_rel = f"checkpoints/{name}.json"
    entries_rel = f"checkpoints/{name}.entries.json.gz"
    meta = {
        "step_id": step_id,
        "attempt": attempt,
        "input_fingerprint": fp.overall,
        "roots": dict(fp.roots),
        "write_scope": scope,
        "fit_cap": True,
    }
    entries_path = run_dir / entries_rel
    entries_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(entries_path, "wb") as handle:
        handle.write(artifacts.canonical_bytes([list(e) for e in fp.entries]))
    # copy files
    total = 0
    fit = True
    files_root = run_dir / "checkpoints" / name / "files"
    for pattern in scope:
        # literal paths only for checkpoint copies
        if any(ch in pattern for ch in "*?"):
            continue
        src = repo / pattern
        if not src.is_file():
            continue
        size = src.stat().st_size
        if total + size > CHECKPOINT_CAP:
            fit = False
            break
        dest = files_root / pattern
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        total += size
    meta["fit_cap"] = fit
    (run_dir / meta_rel).write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return meta_rel, fit


def cmd_admit(repo: Path, step_id: str, *, lease: Optional[str], run_id: Optional[str] = None,
              role: Optional[str] = None, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    ensure_run_kinds()
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, repaired = _open_journal(run_dir, manifest["run_id"])
        events: List[Dict[str, Any]] = []
        if repaired:
            events.append(_new_event(j, manifest["run_id"], "journal_repaired", {
                "bytes_truncated": repaired["bytes_truncated"], "torn_path": repaired["torn_path"],
            }))
            for ev in events:
                j.append(ev)
                state_doc = machine.reduce_event(state_doc, ev)
            events = []
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved), force=False,
                                              noninteractive=_noninteractive())
        if taken:
            manifest["lease"] = new_lease
            events.append(_new_event(j, manifest["run_id"], "lease_taken", taken))
        else:
            manifest["lease"] = new_lease

        if state.is_terminal(state_doc):
            raise RuntimeErr(state.E_RUN_TERMINAL, f"run is {state_doc['phase']}", "start a new run")

        # Cheap idempotency: return the prior admit result without writing (c006deb-5).
        if idempotency_key:
            prior = j.find_idempotency(idempotency_key)
            if prior is not None:
                return {
                    "ok": True,
                    "idempotent": True,
                    "run_id": manifest["run_id"],
                    "step_id": prior.get("step_id") or step_id,
                    "attempt": prior.get("attempt") or (prior.get("data") or {}).get("attempt"),
                    "lease": (manifest.get("lease") or {}).get("token"),
                    "phase": state_doc.get("phase"),
                }

        # Drift checks before admit
        _check_drift_for_admit(repo, run_dir, manifest, state_doc, j, resolved)

        running = [sid for sid, st in state_doc["steps"].items() if st.get("status") == "running"]
        if running and step_id not in running:
            raise RuntimeErr(machine.E_ADMIT_ACTIVE, f"step {running[0]} is still running",
                             "finish, fail or block the active step first")

        ctx: Dict[str, Any] = {"step_id": step_id}
        if step_id.startswith("implement:"):
            ctx["layer"] = step_id.split(":", 1)[1]
            ctx["rework_layers"] = list(state_doc.get("layers") or [])
        try:
            frm, to, guard = machine.transition(state_doc, "admit", ctx)
        except machine.TransitionError as err:
            if err.code == machine.E_TRANSITION_INVALID and state_doc["phase"] not in (
                    "planned", "implementing", "rework", "testing", "qa"):
                raise RuntimeErr(machine.E_ADMIT_PHASE, err.message, err.fix) from err
            raise RuntimeErr(err.code, err.message, err.fix) from err

        profile = _profile(repo)
        plans = []
        for entry in manifest.get("plans") or []:
            p = repo / entry["path"]
            plan_obj, _ = artifacts.load_plan(p)
            plans.append(plan_obj)
        scope = _scope_for_step(step_id, plans, profile)
        fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
        attempt = (state_doc["steps"].get(step_id) or {}).get("attempt", 0) + 1
        if (state_doc["steps"].get(step_id) or {}).get("status") == "blocked":
            attempt = (state_doc["steps"].get(step_id) or {}).get("attempt", 0) + 1
        ck_rel, _fit = _write_checkpoint(run_dir, step_id, attempt, fp, scope, repo)
        journal.crash_maybe("mid_checkpoint")

        role_name = role or (f"implementer" if step_id.startswith("implement:") else ROLE_BY_STEP.get(step_id))
        cmd_records = trust.effective_commands(repo, profile, resolved)
        runnable, untrusted = [], []
        if step_id == "test":
            for rec in cmd_records:
                key = f"{rec.get('root')}:{rec.get('name')}"
                name = rec.get("name")
                if name not in artifacts.TEST_CHECK_COMMANDS and not (
                        name == "build" and rec.get("trusted") and not rec.get("unsafe")):
                    continue
                if rec.get("trusted") and not rec.get("unsafe"):
                    runnable.append(key)
                else:
                    untrusted.append(key)

        # qualified ACs for brief
        ac_list = []
        for plan in plans:
            slug = plan.get("slug") or "plan"
            ac_block = plan.get("acceptance_criteria") or plan.get("ac") or {}
            items = ac_block.get("items") if isinstance(ac_block, dict) else ac_block
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        ac_id = item.get("id") or item.get("ac")
                        text = item.get("text") or item.get("criterion") or ""
                    else:
                        ac_id, text = item, ""
                    if ac_id:
                        q = artifacts.qualify_ac(slug, ac_id)
                        ac_list.append({"ac": q, "text": text})

        admit_data = {
            "attempt": attempt,
            "input_fingerprint": fp.overall,
            "write_scope_count": len(scope),
            "checkpoint": ck_rel,
            "phase": to,
        }
        ev = _new_event(j, manifest["run_id"], "step_admitted", admit_data,
                        step_id=step_id, attempt=attempt, role=role_name,
                        idempotency_key=idempotency_key)
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)
        st = state_doc["steps"][step_id]
        st["write_scope"] = scope
        st["runnable"] = runnable
        st["untrusted"] = untrusted
        trans = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
            data={"from": frm, "to": to, "event": "admit", "guard": guard},
            prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt, role=role_name,
        )
        j.append(trans)
        state_doc = machine.reduce_event(state_doc, trans)
        state_doc["phase"] = to
        state.write_state(run_dir, state_doc)
        manifest = state.write_manifest(run_dir, manifest, heartbeat=True)

        return {
            "ok": True,
            "run_id": manifest["run_id"],
            "step_id": step_id,
            "attempt": attempt,
            "phase": to,
            "role": role_name,
            "write_scope": scope,
            "checkpoint": ck_rel,
            "plan_path": (manifest["plans"][0]["path"] if manifest.get("plans") else None),
            "acceptance_criteria": ac_list,
            "runnable_commands": runnable,
            "untrusted_commands": untrusted,
            "input_fingerprint": fp.overall,
        }


def cmd_start(repo: Path, step_id: str, *, lease: Optional[str], agent_id: Optional[str] = None,
              agent_type: Optional[str] = None, run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        st = state_doc["steps"].get(step_id) or {}
        if st.get("status") != "running":
            raise RuntimeErr(machine.E_ADMIT_PHASE, f"step {step_id} is not running",
                             "admit the step before start")
        events = []
        if taken:
            events.append(_new_event(j, manifest["run_id"], "lease_taken", taken))
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1 + len(events),
            event_type="step_started",
            data={"agent_id": agent_id, "agent_type": agent_type},
            prev_digest=j.last_line_digest if not events else "x",
            step_id=step_id, attempt=st.get("attempt"), agent_id=agent_id,
        )
        for e in events:
            j.append(e)
            state_doc = machine.reduce_event(state_doc, e)
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_started",
            data={"agent_id": agent_id, "agent_type": agent_type},
            prev_digest=j.last_line_digest, step_id=step_id, attempt=st.get("attempt"),
            agent_id=agent_id,
        )
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "step_id": step_id, "agent_id": agent_id, "agent_type": agent_type}


def _kind_for_step(step_id: str) -> str:
    if step_id.startswith("implement:"):
        return "handoff"
    return {"test": "test-report", "review": "review", "scan": "review", "qa": "qa"}.get(step_id, "handoff")


def cmd_finish(repo: Path, step_id: str, *, lease: Optional[str], output: str,
               run_id: Optional[str] = None, followup: bool = False) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    if output == "-":
        text = sys.stdin.read()
    else:
        text = Path(output).read_text(encoding="utf-8")

    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        st = state_doc["steps"].get(step_id) or {}
        if st.get("status") != "running":
            raise RuntimeErr(machine.E_ADMIT_PHASE, f"step {step_id} is not running", "admit the step first")
        attempt = st.get("attempt") or 1
        kind = _kind_for_step(step_id)
        context: Dict[str, Any] = {}
        if kind == "test-report":
            context["runnable"] = st.get("runnable") or []
            context["untrusted"] = st.get("untrusted") or []
        try:
            obj = artifacts.extract(text, kind, context)
        except artifacts.RoleOutputError as err:
            if followup or st.get("agent_id"):
                # record followup then fail on second invalid
                if followup:
                    raise RuntimeErr(artifacts.E_ROLE_OUTPUT_INVALID, err.message, err.fix,
                                     extra={"errors": err.messages}) from err
            raise RuntimeErr(artifacts.E_ROLE_OUTPUT_INVALID, err.message, err.fix,
                             extra={"errors": getattr(err, "messages", [])}) from err

        journal.crash_maybe("before_finish_event")
        handoff_base = f"handoffs/{step_id.replace(':', '_')}.{attempt}"
        json_path = run_dir / f"{handoff_base}.json"
        md_path = run_dir / f"{handoff_base}.md"
        json_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            artifacts.write_report(obj, json_path, md_path)
        except artifacts.ArtifactError as err:
            if err.code != artifacts.E_ARTIFACT_KIND:
                raise
            # Kinds without a Markdown renderer (e.g. review): JSON + stub MD.
            artifacts._atomic_write(json_path, artifacts._json_text(obj))
            artifacts._atomic_write(md_path, f"<!-- daedalus:json kind={kind} sha256={artifacts.digest(obj)} -->\n")
        journal.crash_maybe("after_handoff_write")

        # Scope/diff uses PF-8 exclusions; evidence freshness uses the full fingerprint (P1b / PF-8).
        scope_fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
        full_fp = fingerprint.source(repo, roots=["."])
        input_overall = st.get("input_fingerprint")
        changed: List[str] = []
        entries_path = run_dir / f"checkpoints/{step_id.replace(':', '_')}.{attempt}.entries.json.gz"
        if entries_path.is_file():
            with gzip.open(entries_path, "rb") as handle:
                raw_entries = json.loads(handle.read().decode("utf-8"))
            pre = fingerprint.Fingerprint(input_overall or "sha256:" + "0" * 64, {},
                                          [tuple(e) for e in raw_entries])
            diff = fingerprint.diff_entries(pre, scope_fp)
            changed = sorted(set(diff["added"] + diff["modified"] + diff["deleted"]))
        scope = set(st.get("write_scope") or [])
        out_of_scope = [p for p in changed if scope and p not in scope and not any(
            _glob_match(p, s) for s in scope)]

        ev_rec = evidence.write_claim(
            run_dir,
            kind=kind,
            run_id=manifest["run_id"],
            step_id=step_id,
            attempt=attempt,
            base_revision=manifest.get("base_revision", {}).get("head_sha"),
            head_sha=_head_sha(repo),
            scope="working-tree",
            source_fingerprint=_fp_plain(full_fp),
            digests={
                "plan": manifest.get("plan_set_digest"),
                "policy": manifest.get("policy_digest"),
                "commands": manifest.get("commands_digest"),
            },
            result={"status": _result_status(obj, kind)},
            artifact={"path": f"{handoff_base}.json",
                      "sha256": artifacts.digest(obj)},
        )

        verdict = obj.get("verdict")
        critical_count = None
        if kind == "review":
            claim = obj.get("claim") if isinstance(obj.get("claim"), dict) else {}
            findings = claim.get("findings") or obj.get("findings") or []
            critical_count = sum(1 for f in findings
                                 if str(f.get("severity", "")).lower() in ("critical", "important"))
        blocked_rerun = st.get("block_reason") is not None or any(
            b.get("step_id") == step_id for b in (state_doc.get("blocked") or []))
        tree_unchanged = (input_overall == scope_fp.overall)

        ctx = {
            "step_id": step_id,
            "verdict": verdict,
            "critical_count": critical_count or 0,
            "blocked_rerun": blocked_rerun and step_id in ("test", "qa"),
            "tree_unchanged": tree_unchanged,
            "layer": step_id.split(":", 1)[1] if step_id.startswith("implement:") else None,
        }
        if kind == "test-report" and verdict == "blocked":
            ctx["verdict"] = "blocked"

        try:
            frm, to, guard = machine.transition(state_doc, "finish", ctx)
        except machine.TransitionError as err:
            raise RuntimeErr(err.code, err.message, err.fix) from err

        finish_data = {
            "attempt": attempt,
            "changed_count": len(changed),
            "out_of_scope_count": len(out_of_scope),
            "handoff": f"{handoff_base}.json",
            "checkpoint": st.get("checkpoint"),
            "verdict": verdict,
            "critical_count": critical_count,
            "post_fingerprint": scope_fp.overall,
        }
        events = []
        if taken:
            events.append(_new_event(j, manifest["run_id"], "lease_taken", taken))
        # append chain
        for e in events:
            j.append(e)
            state_doc = machine.reduce_event(state_doc, e)
        fev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_finished",
            data=finish_data, prev_digest=j.last_line_digest,
            step_id=step_id, attempt=attempt, role=st.get("role"),
            evidence_refs=[ev_rec["evidence_id"]],
        )
        j.append(fev)
        state_doc = machine.reduce_event(state_doc, fev)
        eev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="evidence_recorded",
            data={"evidence_id": ev_rec["evidence_id"], "kind": kind, "class": "claim"},
            prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt,
            evidence_refs=[ev_rec["evidence_id"]],
        )
        j.append(eev)
        state_doc = machine.reduce_event(state_doc, eev)
        tev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
            data={"from": frm, "to": to, "event": "finish", "guard": guard},
            prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt,
        )
        j.append(tev)
        state_doc = machine.reduce_event(state_doc, tev)
        state_doc["phase"] = to
        # clear block when finished as done
        if verdict != "blocked":
            state_doc["blocked"] = [b for b in (state_doc.get("blocked") or []) if b.get("step_id") != step_id]
        else:
            # ensure blocked list
            if not any(b.get("step_id") == step_id for b in (state_doc.get("blocked") or [])):
                state_doc.setdefault("blocked", []).append({
                    "step_id": step_id,
                    "reason": "env:test-report",
                    "phase": frm,
                })
        if to == "awaiting_human" and verdict in ("BLOCKED", "blocked"):
            state_doc["pending_decision"] = {
                "kind": "qa_blocked" if step_id == "qa" else "step_blocked",
                "options": ["rerun_blocked", "abort"],
                "resume_to": "verifying",
                "message": f"{step_id} is BLOCKED (env)",
                "context": {},
            }
            state_doc["return_to"] = "verifying"
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "step_id": step_id, "attempt": attempt, "phase": to,
                "handoff": f"{handoff_base}.json", "evidence_id": ev_rec["evidence_id"],
                "changed_count": len(changed), "out_of_scope_count": len(out_of_scope)}


def _glob_match(path: str, pattern: str) -> bool:
    import fnmatch
    return fnmatch.fnmatch(path, pattern)


def _result_status(obj: Dict[str, Any], kind: str) -> str:
    if kind == "test-report":
        v = obj.get("verdict")
        return "pass" if v == "pass" else ("blocked" if v == "blocked" else "fail")
    if kind == "qa":
        v = str(obj.get("verdict") or "").upper()
        return "pass" if v in ("PASS", "N/A") else ("blocked" if v == "BLOCKED" else "fail")
    if kind == "review":
        findings = obj.get("findings") or []
        bad = any(str(f.get("severity", "")).lower() in ("critical", "important") for f in findings)
        return "fail" if bad else "pass"
    return "pass"


def cmd_fail(repo: Path, step_id: str, *, lease: Optional[str], reason: str,
             run_id: Optional[str] = None) -> Dict[str, Any]:
    return _end_attempt(repo, step_id, lease, run_id, "step_failed", {"attempt": 0, "code": reason})


def cmd_block(repo: Path, step_id: str, *, lease: Optional[str], reason: str,
              run_id: Optional[str] = None) -> Dict[str, Any]:
    if not reason.startswith("env:"):
        reason = f"env:{reason}"
    return _end_attempt(repo, step_id, lease, run_id, "step_blocked", {"attempt": 0, "reason": reason})


def _end_attempt(repo: Path, step_id: str, lease: Optional[str], run_id: Optional[str],
                 etype: str, data: Dict[str, Any]) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        st = state_doc["steps"].get(step_id) or {}
        if st.get("status") != "running":
            raise RuntimeErr(machine.E_ADMIT_PHASE, f"step {step_id} is not running", "admit first")
        data = dict(data, attempt=st.get("attempt") or 1)
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type=etype, data=data,
            prev_digest=j.last_line_digest, step_id=step_id, attempt=data["attempt"],
        )
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "step_id": step_id, "event": etype, "phase": state_doc["phase"]}


# ---------- drift ----------

def _check_drift_for_admit(repo: Path, run_dir: Path, manifest: Dict[str, Any], state_doc: Dict[str, Any],
                           j: journal.Journal, resolved: Any, *, check_source: bool = True) -> None:
    plan_changed = False
    for entry in manifest.get("plans") or []:
        path = repo / entry["path"]
        check = artifacts.check_plan(path)
        if check.status == "diverged":
            raise RuntimeErr(artifacts.E_ARTIFACT_DIVERGED,
                             f"{entry['path']} Markdown/JSON diverged",
                             "run artifacts.py sync")
        _plan, digest = artifacts.load_plan(path)
        if digest != entry.get("plan_digest"):
            ev = _new_event(j, manifest["run_id"], "drift_detected", {
                "kind": "plan", "old": entry.get("plan_digest") or "", "new": digest,
            })
            j.append(ev)
            state_doc.update(machine.reduce_event(state_doc, ev))
            entry["plan_digest"] = digest
            plan_changed = True
    if plan_changed:
        # AC-7 / c006deb-2: digest change invalidates bound gate evidence and reopens gates.
        manifest["plan_set_digest"] = _plan_set_digest(
            [p.get("plan_digest") or "" for p in (manifest.get("plans") or [])]
        )
        _invalidate_gate_evidence(run_dir, state_doc, j, ("test", "review", "qa"), "plan")
        _reopen_to_earliest_gate_phase(state_doc)
    policy = resolved.policy_digest()
    if policy != manifest.get("policy_digest"):
        ev = _new_event(j, manifest["run_id"], "drift_detected", {
            "kind": "policy", "old": manifest.get("policy_digest") or "", "new": policy,
        })
        j.append(ev)
        state_doc.update(machine.reduce_event(state_doc, ev))
        _invalidate_gate_evidence(run_dir, state_doc, j, ("test", "review", "qa"), "policy")
        manifest["policy_digest"] = policy
        _reopen_to_earliest_gate_phase(state_doc)
    profile = _profile(repo)
    cmds = trust.commands_digest(trust.effective_commands(repo, profile, resolved))
    if cmds != manifest.get("commands_digest"):
        ev = _new_event(j, manifest["run_id"], "drift_detected", {
            "kind": "commands", "old": manifest.get("commands_digest") or "", "new": cmds,
        })
        j.append(ev)
        state_doc.update(machine.reduce_event(state_doc, ev))
        _invalidate_gate_evidence(run_dir, state_doc, j, ("test",), "commands")
        manifest["commands_digest"] = cmds
        if (state_doc.get("steps") or {}).get("test", {}).get("status") == "pending":
            _reopen_to_earliest_gate_phase(state_doc)
    running = [sid for sid, st in state_doc["steps"].items() if st.get("status") == "running"]
    # Skip source check when reconcile already parked the run for a human decision.
    if (check_source and not running
            and state_doc.get("phase") not in (*machine.TERMINAL, "awaiting_human")
            and not state_doc.get("pending_decision")):
        fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
        last = (state_doc.get("last_post_fingerprint") or {}).get("overall")
        baseline = (manifest.get("base_revision") or {}).get("fingerprint", {}).get("overall")
        expected = last or baseline
        if expected and fp.overall != expected:
            raise RuntimeErr(
                machine.E_DRIFT_SOURCE,
                "working tree changed outside a running step",
                "resume and choose adopt_baseline or abort",
                extra={"pending_decision": {
                    "kind": "source_drift",
                    "options": ["adopt_baseline", "abort"],
                    "resume_to": state_doc.get("phase"),
                    "message": "unexplained source change",
                }},
            )


def _reopen_to_earliest_gate_phase(state_doc: Dict[str, Any]) -> None:
    """Move phase back to the earliest gate whose step is pending (plan §3.9)."""
    order = [("test", "testing"), ("review", "reviewing"), ("qa", "qa")]
    phase_rank = {"testing": 0, "reviewing": 1, "qa": 2, "verifying": 3}
    current = state_doc.get("phase")
    if current not in phase_rank:
        return
    for sid, phase in order:
        st = (state_doc.get("steps") or {}).get(sid) or {}
        if st.get("status") == "pending" and phase_rank[phase] <= phase_rank[current]:
            state_doc["phase"] = phase
            return


def _invalidate_gate_evidence(run_dir: Path, state_doc: Dict[str, Any], j: journal.Journal,
                              steps: Sequence[str], reason: str) -> None:
    ids = []
    for sid in steps:
        st = (state_doc.get("steps") or {}).get(sid)
        if not isinstance(st, dict):
            continue
        if st.get("evidence_id"):
            ids.append(st["evidence_id"])
        if st.get("status") in ("done", "failed"):
            st["status"] = "pending"
    if ids:
        ev = _new_event(j, state_doc["run_id"], "evidence_invalidated", {"ids": ids, "reason": reason})
        j.append(ev)
        state_doc.update(machine.reduce_event(state_doc, ev))


def _gate_context(repo: Path, run_dir: Path, manifest: Dict[str, Any], state_doc: Dict[str, Any]) -> Dict[str, Any]:
    records = evidence.load_all(run_dir)
    fp = fingerprint.source(repo, roots=["."])
    current = {
        "source_fingerprint": _fp_plain(fp),
        "digests": {
            "plan": manifest.get("plan_set_digest"),
            "policy": manifest.get("policy_digest"),
            "commands": manifest.get("commands_digest"),
        },
        "head_sha": _head_sha(repo),
        "dirty": True,
    }
    test_rec = _latest_ev(records, "test-report")
    review_rec = _latest_ev(records, "review")
    qa_rec = _latest_ev(records, "qa")
    test_verdict = "pass"
    uncovered: List[str] = []
    critical_count = 0
    test_step = state_doc["steps"].get("test") or {}
    if test_step.get("handoff"):
        try:
            report = artifacts.load(run_dir / test_step["handoff"], "test-report")
            test_verdict = report.get("verdict") or "fail"
            deferred = set(state_doc.get("ac_deferred") or [])
            for row in report.get("ac_coverage") or []:
                ac = row.get("ac")
                if row.get("status") != "covered" and ac not in deferred:
                    uncovered.append(ac)
            for entry in manifest.get("plans") or []:
                plan, _ = artifacts.load_plan(repo / entry["path"])
                slug = plan.get("slug") or entry.get("slug")
                ac_block = plan.get("acceptance_criteria") or plan.get("ac") or {}
                items = ac_block.get("items") if isinstance(ac_block, dict) else ac_block
                covered = {r.get("ac") for r in (report.get("ac_coverage") or []) if r.get("status") == "covered"}
                if isinstance(items, list):
                    for item in items:
                        ac_id = item.get("id") if isinstance(item, dict) else item
                        q = artifacts.qualify_ac(slug, ac_id)
                        if q not in covered and q not in deferred and q not in uncovered:
                            uncovered.append(q)
        except (artifacts.ArtifactError, OSError):
            test_verdict = "fail"
    review_step = state_doc["steps"].get("review") or {}
    if review_step.get("handoff"):
        try:
            rev = artifacts.load(run_dir / review_step["handoff"])
            claim = rev.get("claim") if isinstance(rev.get("claim"), dict) else {}
            findings = claim.get("findings") or rev.get("findings") or []
            critical_count = sum(1 for f in findings
                                 if str(f.get("severity", "")).lower() in ("critical", "important"))
        except (artifacts.ArtifactError, OSError, ValueError):
            critical_count = 0
    qa_verdict = None
    qa_step = state_doc["steps"].get("qa") or {}
    if qa_step.get("handoff"):
        try:
            qa = artifacts.load(run_dir / qa_step["handoff"], "qa")
            qa_verdict = qa.get("verdict")
        except (artifacts.ArtifactError, OSError):
            qa_verdict = None

    def stale(rec: Optional[Dict[str, Any]]) -> bool:
        if rec is None:
            return True
        return not evidence.freshness(rec, current).get("fresh")

    approved = any(r.get("kind") == "approve" and r.get("class") == "human" for r in records)
    return {
        "test_verdict": test_verdict,
        "uncovered_acs": uncovered,
        "critical_count": critical_count,
        "review_stale": stale(review_rec) if (state_doc.get("tier") != "trivial") else False,
        "test_stale": stale(test_rec),
        "qa_stale": stale(qa_rec) if state_doc.get("ui_required") else False,
        "qa_verdict": qa_verdict,
        "approved": approved,
        "unresolved_drift": False,
    }


def _latest_ev(records: List[Dict[str, Any]], kind: str) -> Optional[Dict[str, Any]]:
    matched = [r for r in records if r.get("kind") == kind]
    return matched[-1] if matched else None


def cmd_complete(repo: Path, *, lease: Optional[str], run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        if state_doc.get("phase") != "verifying":
            raise RuntimeErr(machine.E_TRANSITION_INVALID,
                             f"complete requires phase verifying (now {state_doc.get('phase')})",
                             "finish remaining steps until verifying")
        gctx = _gate_context(repo, run_dir, manifest, state_doc)
        code, target, message = machine.evaluate_gates(state_doc, gctx)
        if code is None:
            ctx = {"complete_ok": True}
            frm, to, guard = machine.transition(state_doc, "complete", ctx)
            fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
            if taken:
                ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
                j.append(ev)
                state_doc = machine.reduce_event(state_doc, ev)
            tev = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
                data={"from": frm, "to": to, "event": "complete", "guard": guard},
                prev_digest=j.last_line_digest,
            )
            j.append(tev)
            state_doc = machine.reduce_event(state_doc, tev)
            cev = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="run_completed",
                data={"fingerprint": fp.overall}, prev_digest=j.last_line_digest,
            )
            j.append(cev)
            state_doc = machine.reduce_event(state_doc, cev)
            state_doc["phase"] = "ready"
            state.write_state(run_dir, state_doc)
            state.write_manifest(run_dir, manifest, heartbeat=True)
            return {"ok": True, "phase": "ready", "run_id": manifest["run_id"]}

        refuse = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="completion_refused",
            data={"code": code, "gate": code}, prev_digest=j.last_line_digest,
        )
        j.append(refuse)
        state_doc = machine.reduce_event(state_doc, refuse)
        ctx = {"complete_ok": False, "complete_target": target}
        try:
            frm, to, guard = machine.transition(state_doc, "complete", ctx)
            tev = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
                data={"from": frm, "to": to, "event": "complete", "guard": guard},
                prev_digest=j.last_line_digest,
            )
            j.append(tev)
            state_doc = machine.reduce_event(state_doc, tev)
            state_doc["phase"] = to
            if to == "awaiting_human":
                options = ["abort"]
                if code == machine.E_COMPLETE_BLOCKED_ENV:
                    options = ["rerun_blocked", "abort"]
                elif code == machine.E_COMPLETE_SCOPE_UNDECIDED:
                    options = ["accept_scope", "abort"]
                state_doc["pending_decision"] = {
                    "kind": code, "options": options, "resume_to": "verifying",
                    "message": message or code, "context": {},
                }
        except machine.TransitionError:
            pass
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        fix = {
            machine.E_COMPLETE_BLOCKED_ENV: "clear the blocker, then workflow.py decide rerun_blocked",
            machine.E_COMPLETE_CRITICAL_OPEN: "attach a rework plan and fix Critical findings",
            machine.E_COMPLETE_TESTS_FAILING: "fix failing tests or mark pre_existing",
            machine.E_COMPLETE_AC_UNCOVERED: "cover every qualified AC in the test report",
            machine.E_COMPLETE_REVIEW_STALE: "re-admit review against the current tree",
            machine.E_COMPLETE_TESTS_STALE: "re-admit test against the current tree",
            machine.E_COMPLETE_QA_STALE: "re-admit qa or treat as N/A",
            machine.E_COMPLETE_SCOPE_UNDECIDED: "decide accept_scope or discard out-of-scope paths",
            machine.E_COMPLETE_APPROVAL_MISSING: "record an approve decision",
            machine.E_COMPLETE_STEPS_OPEN: "admit and finish the open step",
            machine.E_COMPLETE_DRIFT: "resolve drift with adopt_baseline or abort",
        }.get(code, "inspect status --json and follow the code")
        raise RuntimeErr(code, message or code, fix, extra={"phase": state_doc["phase"]})


def cmd_resume(repo: Path, run_id: Optional[str] = None, *, lease: Optional[str] = None,
               force: bool = False) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        _compat_check(manifest)
        j, repaired = _open_journal(run_dir, manifest["run_id"])
        if repaired:
            ev = _new_event(j, manifest["run_id"], "journal_repaired", {
                "bytes_truncated": repaired["bytes_truncated"], "torn_path": repaired["torn_path"],
            })
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved), force=force,
                                              noninteractive=_noninteractive())
        if taken:
            manifest["lease"] = new_lease
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        else:
            lease_obj = dict(manifest.get("lease") or {})
            if lease and lease == lease_obj.get("token"):
                lease_obj["heartbeat"] = _utc_iso()
                manifest["lease"] = lease_obj
            else:
                manifest["lease"] = new_lease

        ttl = _ttl(resolved)
        running = [(sid, st) for sid, st in state_doc["steps"].items() if st.get("status") == "running"]
        if running and (manifest.get("lease") or {}).get("host_pid") is None:
            for sid, st in running:
                opened = st.get("opened_at")
                if opened:
                    age = time.time() - state._parse_iso(opened)
                    if age < 2 * ttl * 60 and _noninteractive():
                        raise RuntimeErr(state.E_NEEDS_HUMAN,
                                         f"another session may still be working on {sid}",
                                         "confirm reconcile_now or wait",
                                         extra={"pending_decision": {
                                             "kind": "reconcile_confirm",
                                             "options": ["reconcile_now", "wait"],
                                             "resume_to": state_doc.get("phase"),
                                             "message": f"young running attempt on {sid}",
                                         }})
        report = reconcile_locked(repo, run_dir, manifest, state_doc, j)
        state_doc = report["state"]
        # Digests always; skip source when we just reconciled a running attempt (its edits are expected)
        # or when reconcile already parked the run for a human (scenario 6).
        _check_drift_for_admit(
            repo, run_dir, manifest, state_doc, j, resolved,
            check_source=not bool(report.get("outcomes")),
        )
        state.write_state(run_dir, state_doc)
        manifest = state.write_manifest(run_dir, manifest, heartbeat=True)
        return {
            "ok": True,
            "run_id": manifest["run_id"],
            "lease": manifest["lease"]["token"],
            "phase": state_doc["phase"],
            "reconciled": report.get("outcomes", []),
        }


def _compat_check(manifest: Dict[str, Any]) -> None:
    formats = manifest.get("formats") or {}
    for kind, major in formats.items():
        decision = migrate.compat(kind, int(major))
        if decision in ("ok", "migrate"):
            continue
        current = artifacts.current_major(kind) if kind in artifacts.kinds() else 1
        if int(major) > current:
            raise RuntimeErr("E_VERSION_NEWER", f"{kind}/{major} is newer than this Daedalus",
                             "upgrade Daedalus or finish the run on the version that wrote it")
        raise RuntimeErr("E_VERSION_TOO_OLD", f"{kind}/{major} is older than the supported range",
                         "migrate with the version that wrote it, or start a new run")


def reconcile_locked(repo: Path, run_dir: Path, manifest: Dict[str, Any], state_doc: Dict[str, Any],
                     j: journal.Journal) -> Dict[str, Any]:
    outcomes = []
    running = [(sid, dict(st)) for sid, st in state_doc["steps"].items() if st.get("status") == "running"]
    if not running:
        fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
        last = (state_doc.get("last_post_fingerprint") or {}).get("overall")
        baseline = (manifest.get("base_revision") or {}).get("fingerprint", {}).get("overall")
        expected = last or baseline
        if expected and fp.overall != expected and state_doc.get("phase") not in machine.TERMINAL:
            prev = state_doc.get("phase")
            state_doc["phase"] = "awaiting_human"
            state_doc["pending_decision"] = {
                "kind": "source_drift",
                "options": ["adopt_baseline", "abort"],
                "resume_to": prev,
                "message": "fingerprint changed with no running step",
                "context": {},
            }
            outcomes.append({"scenario": 6, "outcome": "awaiting_human"})
        return {"state": state_doc, "outcomes": outcomes}

    for step_id, st in running:
        attempt = st.get("attempt") or 1
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_interrupted",
            data={"attempt": attempt}, prev_digest=j.last_line_digest,
            step_id=step_id, attempt=attempt,
        )
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)

        handoff = run_dir / f"handoffs/{step_id.replace(':', '_')}.{attempt}.json"
        scope = set(st.get("write_scope") or [])
        post_fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
        changed: List[str] = []
        entries_path = run_dir / f"checkpoints/{step_id.replace(':', '_')}.{attempt}.entries.json.gz"
        if entries_path.is_file() and st.get("input_fingerprint"):
            with gzip.open(entries_path, "rb") as handle:
                raw_entries = json.loads(handle.read().decode("utf-8"))
            pre = fingerprint.Fingerprint(st["input_fingerprint"], {}, [tuple(e) for e in raw_entries])
            diff = fingerprint.diff_entries(pre, post_fp)
            changed = sorted(set(diff["added"] + diff["modified"] + diff["deleted"]))

        if handoff.is_file():
            try:
                artifacts.load(handoff)
                scenario, outcome = 3, "finished"
            except artifacts.ArtifactError:
                scenario, outcome = 2, "awaiting_human"
        elif step_id in ("review", "qa"):
            # Read-only / external gates: empty trees still scenario 5 (not "no change" fail).
            intents = [i for i in (state_doc.get("external_intents") or [])
                       if i.get("step_id") == step_id and i.get("outcome") is None]
            scenario, outcome = (5, "awaiting_human") if intents else (5, "rerun")
        elif not changed:
            scenario, outcome = 1, "failed"
        elif step_id == "test":
            scenario, outcome = 4, "rerun"
        elif scope and all(p in scope or any(_glob_match(p, s) for s in scope) for p in changed):
            scenario, outcome = 2, "awaiting_human"
        else:
            scenario, outcome = 6, "awaiting_human"

        rev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_reconciling",
            data={"attempt": attempt, "scenario": scenario}, prev_digest=j.last_line_digest,
            step_id=step_id, attempt=attempt,
        )
        j.append(rev)
        state_doc = machine.reduce_event(state_doc, rev)
        done = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_reconciled",
            data={"attempt": attempt, "outcome": outcome, "scenario": scenario},
            prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt,
        )
        j.append(done)
        state_doc = machine.reduce_event(state_doc, done)
        if outcome == "finished":
            # Scenario 3: journal step_finished (+ evidence) so replay retains the handoff (c006deb-4).
            state_doc = _reconcile_finish_from_handoff(
                repo, run_dir, manifest, state_doc, j,
                step_id=step_id, attempt=attempt, changed=changed, st=st,
            )
        elif outcome == "awaiting_human":
            state_doc["phase"] = "awaiting_human"
            options = ["continue", "discard_partial", "keep_for_human"] if scenario == 2 else ["adopt_baseline", "abort"]
            if scenario == 5:
                options = ["confirm_external", "abort"]
            state_doc["pending_decision"] = {
                "kind": f"reconcile_{scenario}",
                "options": options,
                "resume_to": "verifying",
                "message": f"reconcile scenario {scenario} for {step_id}",
                "context": {"step_id": step_id, "attempt": attempt, "scenario": scenario},
            }
        elif outcome in ("rerun", "failed"):
            state_doc["steps"][step_id]["status"] = "pending"
        outcomes.append({"step_id": step_id, "scenario": scenario, "outcome": outcome})
    return {"state": state_doc, "outcomes": outcomes}


def _reconcile_finish_from_handoff(
    repo: Path, run_dir: Path, manifest: Dict[str, Any], state_doc: Dict[str, Any],
    j: journal.Journal, *, step_id: str, attempt: int, changed: List[str], st: Dict[str, Any],
) -> Dict[str, Any]:
    """Append step_finished + evidence_recorded from an on-disk handoff (reconcile scenario 3)."""
    handoff_rel = f"handoffs/{step_id.replace(':', '_')}.{attempt}.json"
    handoff_path = run_dir / handoff_rel
    obj = artifacts.load(handoff_path)
    kind = _kind_for_step(step_id)
    full_fp = fingerprint.source(repo, roots=["."])
    scope_fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
    ev_rec = evidence.write_claim(
        run_dir,
        kind=kind,
        run_id=manifest["run_id"],
        step_id=step_id,
        attempt=attempt,
        base_revision=manifest.get("base_revision", {}).get("head_sha"),
        head_sha=_head_sha(repo),
        scope="working-tree",
        source_fingerprint=_fp_plain(full_fp),
        digests={
            "plan": manifest.get("plan_set_digest"),
            "policy": manifest.get("policy_digest"),
            "commands": manifest.get("commands_digest"),
        },
        result={"status": _result_status(obj, kind)},
        artifact={"path": handoff_rel, "sha256": artifacts.digest(obj)},
    )
    verdict = obj.get("verdict")
    critical_count = None
    if kind == "review":
        claim = obj.get("claim") if isinstance(obj.get("claim"), dict) else {}
        findings = claim.get("findings") or obj.get("findings") or []
        critical_count = sum(1 for f in findings
                             if str(f.get("severity", "")).lower() in ("critical", "important"))
    # Mirror cmd_finish: journal out-of-scope so G9 / out_of_scope_pending stay honest (c006deb-7).
    scope = set(st.get("write_scope") or [])
    out_of_scope = [p for p in changed if scope and p not in scope and not any(
        _glob_match(p, s) for s in scope)]
    finish_data = {
        "attempt": attempt,
        "changed_count": len(changed),
        "out_of_scope_count": len(out_of_scope),
        "handoff": handoff_rel,
        "checkpoint": st.get("checkpoint"),
        "verdict": verdict,
        "critical_count": critical_count,
        "post_fingerprint": scope_fp.overall,
    }
    fev = journal.build_event(
        run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="step_finished",
        data=finish_data, prev_digest=j.last_line_digest,
        step_id=step_id, attempt=attempt, role=st.get("role"),
        evidence_refs=[ev_rec["evidence_id"]],
    )
    j.append(fev)
    state_doc = machine.reduce_event(state_doc, fev)
    eev = journal.build_event(
        run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="evidence_recorded",
        data={"evidence_id": ev_rec["evidence_id"], "kind": kind, "class": "claim"},
        prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt,
        evidence_refs=[ev_rec["evidence_id"]],
    )
    j.append(eev)
    state_doc = machine.reduce_event(state_doc, eev)
    ctx = {
        "step_id": step_id,
        "verdict": verdict,
        "critical_count": critical_count or 0,
        "blocked_rerun": False,
        "tree_unchanged": True,
        "layer": step_id.split(":", 1)[1] if step_id.startswith("implement:") else None,
    }
    if kind == "test-report" and verdict == "blocked":
        ctx["verdict"] = "blocked"
    try:
        frm, to, guard = machine.transition(state_doc, "finish", ctx)
    except machine.TransitionError:
        # Handoff validates; keep phase if the table has no finish edge from here.
        return state_doc
    tev = journal.build_event(
        run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
        data={"from": frm, "to": to, "event": "finish", "guard": guard},
        prev_digest=j.last_line_digest, step_id=step_id, attempt=attempt,
    )
    j.append(tev)
    state_doc = machine.reduce_event(state_doc, tev)
    state_doc["phase"] = to
    return state_doc


def cmd_reconcile(repo: Path, *, lease: Optional[str], run_id: Optional[str] = None) -> Dict[str, Any]:
    return cmd_resume(repo, run_id, lease=lease, force=False)


def cmd_decide(repo: Path, option: str, *, lease: Optional[str], run_id: Optional[str] = None,
               confirm: bool = False, note: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        pending = state_doc.get("pending_decision")
        if not pending:
            raise RuntimeErr(machine.E_NEEDS_DECISION, "no pending decision",
                             "status shows when a decision is required")
        if option not in (pending.get("options") or []):
            raise RuntimeErr(machine.E_NEEDS_DECISION,
                             f"option {option!r} is not in {pending.get('options')}",
                             f"choose one of: {', '.join(pending.get('options') or [])}")
        if _noninteractive() and option in ("force", "discard_partial", "abort") and not confirm:
            raise RuntimeErr(state.E_NEEDS_HUMAN, "this decision needs a human confirmation",
                             "re-run interactively or pass --confirm after the user answers",
                             extra={"pending_decision": pending})
        kind = pending.get("kind") or "decision"
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        ev_id = None
        if option == "approve" or kind == "approve":
            fp = fingerprint.source(repo, roots=["."])
            rec = evidence.write_human(
                run_dir, kind="approve", run_id=manifest["run_id"], step_id="approve", attempt=1,
                source_fingerprint=_fp_plain(fp),
                digests={"plan": manifest.get("plan_set_digest"), "policy": manifest.get("policy_digest"),
                         "commands": manifest.get("commands_digest")},
                result={"status": "pass"},
            )
            ev_id = rec["evidence_id"]
        if option == "adopt_baseline":
            fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
            ids = list(state_doc.get("evidence_ids") or [])
            if ids:
                inv = journal.build_event(
                    run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="evidence_invalidated",
                    data={"ids": ids, "reason": "adopt_baseline"}, prev_digest=j.last_line_digest,
                )
                j.append(inv)
                state_doc = machine.reduce_event(state_doc, inv)
            base = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="baseline_adopted",
                data={"fingerprint": fp.overall, "invalidated_count": len(ids)},
                prev_digest=j.last_line_digest,
            )
            j.append(base)
            state_doc = machine.reduce_event(state_doc, base)
            for sid, st in state_doc["steps"].items():
                if sid in ("test", "review", "qa", "scan") and st.get("status") == "done":
                    st["status"] = "pending"
        ctx = {"option": option, "step_id": (pending.get("context") or {}).get("step_id")}
        try:
            frm, to, guard = machine.transition(state_doc, "decide", ctx)
        except machine.TransitionError:
            frm, to, guard = state_doc.get("phase"), pending.get("resume_to") or state_doc.get("phase"), "decide_option"
            if option == "abort":
                to = "cancelled"
        dec = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="decision_recorded",
            data={"kind": kind, "option": option, "evidence_id": ev_id},
            prev_digest=j.last_line_digest,
        )
        j.append(dec)
        state_doc = machine.reduce_event(state_doc, dec)
        tev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
            data={"from": frm, "to": to, "event": "decide", "guard": guard},
            prev_digest=j.last_line_digest,
        )
        j.append(tev)
        state_doc = machine.reduce_event(state_doc, tev)
        state_doc["phase"] = to
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "option": option, "phase": to}


def cmd_transition(repo: Path, to: str, *, lease: Optional[str], reason: str = "",
                   run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        frm, dest, guard = machine.transition(state_doc, "transition", {"to": to, "reason": reason})
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        tev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
            data={"from": frm, "to": dest, "event": f"transition:{to}", "guard": guard},
            prev_digest=j.last_line_digest,
        )
        j.append(tev)
        state_doc = machine.reduce_event(state_doc, tev)
        state_doc["phase"] = dest
        if dest == "awaiting_human":
            state_doc["pending_decision"] = {
                "kind": "transition", "options": ["resume", "abort"], "resume_to": frm,
                "message": reason or "awaiting human", "context": {},
            }
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "phase": dest}


def cmd_rework(repo: Path, plan_path: Path, *, lease: Optional[str],
               run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    plan, digest = _load_plan_checked(plan_path)
    layers = _layer_order(plan)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        frm, to, guard = machine.transition(state_doc, "rework", {"cap_reached": False})
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        round_n = (state_doc.get("round") or 0) + 1
        # Invalidate gate evidence while statuses are still done/failed (before rework_attached reopens).
        _invalidate_gate_evidence(run_dir, state_doc, j, ("test", "review", "scan", "qa"), "rework")
        rev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="rework_attached",
            data={"plan_digest": digest, "round": round_n, "layers": layers,
                  "path": os.path.relpath(str(plan_path), str(repo)).replace("\\", "/")},
            prev_digest=j.last_line_digest,
        )
        j.append(rev)
        state_doc = machine.reduce_event(state_doc, rev)
        tev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="state_transitioned",
            data={"from": frm, "to": to, "event": "rework", "guard": guard},
            prev_digest=j.last_line_digest,
        )
        j.append(tev)
        state_doc = machine.reduce_event(state_doc, tev)
        state_doc["phase"] = to
        slug = plan.get("slug") or plan_path.stem
        manifest["plans"].append({
            "path": os.path.relpath(str(plan_path), str(repo)).replace("\\", "/"),
            "json_path": None, "plan_digest": digest, "slug": slug,
        })
        manifest["plan_set_digest"] = _plan_set_digest([p["plan_digest"] for p in manifest["plans"]])
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "round": round_n, "layers": layers, "phase": to}


def cmd_cancel(repo: Path, *, lease: Optional[str], reason: str = "",
               run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    before = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="run_cancelled",
            data={"reason": reason or "cancelled"}, prev_digest=j.last_line_digest,
        )
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)
        state_doc["phase"] = "cancelled"
        state.write_state(run_dir, state_doc)
        state.write_manifest(run_dir, manifest, heartbeat=True)
    after = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
    return {"ok": True, "phase": "cancelled", "fingerprint_unchanged": before.overall == after.overall}


def cmd_status(repo: Path, run_id: Optional[str] = None, *, drift: bool = False) -> Dict[str, Any]:
    try:
        run_dir = state.discover_run(repo, run_id)
    except state.StateError as err:
        if err.code == state.E_RUN_NOT_FOUND and run_id is None:
            # Fall back to the latest run (including terminal) so status after complete still works.
            runs = state.list_runs(repo)
            if not runs:
                return {"ok": True, "runs": [], "active": None}
            run_dir = runs[-1]
        else:
            raise RuntimeErr(err.code, err.message, err.fix, err.exit_code, err.extra) from err
    manifest = state.load_manifest(run_dir)
    state_doc = state.load_state(run_dir)
    j = journal.Journal(run_dir / journal.EVENTS_NAME, manifest["run_id"])
    try:
        j.open_and_verify(repair_torn=False)
        journal_ok, journal_error = True, None
    except journal.JournalError as err:
        journal_ok, journal_error = False, err.as_dict()
    gctx: Dict[str, Any] = {}
    if state_doc.get("phase") == "verifying":
        try:
            gctx = _gate_context(repo, run_dir, manifest, state_doc)
        except (artifacts.ArtifactError, OSError, KeyError, TypeError, ValueError):
            gctx = {}
    out: Dict[str, Any] = {
        "ok": True,
        "run_id": manifest["run_id"],
        "phase": state_doc.get("phase"),
        "tier": state_doc.get("tier"),
        "seq": state_doc.get("seq"),
        "journal_ok": journal_ok,
        "journal_error": journal_error,
        "steps": {k: {"status": v.get("status"), "attempt": v.get("attempt")}
                  for k, v in (state_doc.get("steps") or {}).items()},
        "pending_decision": state_doc.get("pending_decision"),
        "owner": {
            "host": (manifest.get("lease") or {}).get("host"),
            "host_pid": (manifest.get("lease") or {}).get("host_pid"),
            "heartbeat": (manifest.get("lease") or {}).get("heartbeat"),
        },
        "completion": machine.completion_status(state_doc, gctx),
        "daedalus_version": manifest.get("daedalus_version"),
    }
    if drift:
        try:
            fp = fingerprint.source(repo, roots=["."], extra_exclusions=DRIFT_EXCLUSIONS)
            last = (state_doc.get("last_post_fingerprint") or {}).get("overall")
            out["drift"] = {"current": fp.overall, "last_post": last, "changed": last != fp.overall}
        except (fingerprint.FingerprintError, OSError) as err:
            out["drift"] = {"error": str(err)}
    return out


def cmd_repair(repo: Path, *, lease: Optional[str], truncate_to: int, confirm: bool = False,
               run_id: Optional[str] = None) -> Dict[str, Any]:
    if not confirm:
        raise RuntimeErr(state.E_NEEDS_HUMAN, "repair requires --confirm",
                         "pass --confirm after backing up / reviewing the journal")
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        new_lease, _taken = _assert_lease(manifest, lease, _ttl(resolved), force=True,
                                               noninteractive=_noninteractive())
        manifest["lease"] = new_lease
        j = journal.Journal(run_dir / journal.EVENTS_NAME, manifest["run_id"])
        try:
            j.open_and_verify(repair_torn=True)
        except journal.JournalError:
            raw = (run_dir / journal.EVENTS_NAME).read_bytes() if (run_dir / journal.EVENTS_NAME).exists() else b""
            lines = [ln for ln in raw.split(b"\n") if ln]
            j._lines, j._events = [], []
            expected = journal.genesis_digest(manifest["run_id"])
            for line in lines:
                try:
                    obj = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    break
                if obj.get("prev_digest") != expected or obj.get("seq") != len(j._events) + 1:
                    break
                j._events.append(obj)
                j._lines.append(line)
                expected = journal.line_digest(line)
        backup = j.truncate_to(truncate_to, run_dir / "backups")
        state_doc = j.replay({
            "schema": "daedalus.run-state/1", "run_id": manifest["run_id"], "seq": 0, "phase": "planned",
            "tier": manifest.get("tier") or "standard", "steps": {}, "round": 0, "pending_decision": None,
            "last_post_fingerprint": None, "return_to": None, "blocked": [], "out_of_scope_pending": [],
            "ac_deferred": [], "layers": list(state_doc.get("layers") or []),
            "ui_required": bool(state_doc.get("ui_required")), "evidence_ids": [],
            "invalidated_evidence": [], "external_intents": [],
        }, machine.reduce_event)
        ev = journal.build_event(
            run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="journal_truncated",
            data={"to_seq": truncate_to, "backup": str(backup.relative_to(run_dir))},
            prev_digest=j.last_line_digest,
        )
        j.append(ev)
        state_doc = machine.reduce_event(state_doc, ev)
        state.write_state(run_dir, state_doc, crash_before_rename="", crash_after_rename="")
        state.write_manifest(run_dir, manifest, heartbeat=True)
        return {"ok": True, "truncated_to": truncate_to, "backup": str(backup)}


def cmd_migrate_run(repo: Path, run_id: Optional[str] = None, *, lease: Optional[str] = None,
                    dry_run: bool = False) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        new_lease, _taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        reports = []
        for name in (state.MANIFEST_NAME, state.STATE_NAME, state.USAGE_NAME):
            path = run_dir / name
            if path.is_file():
                reports.append(migrate.migrate_in(path, repo, dry_run=dry_run))
        if not dry_run:
            state.write_manifest(run_dir, state.load_manifest(run_dir), heartbeat=True)
        return {"ok": True, "reports": reports, "dry_run": dry_run}


def cmd_external(repo: Path, action: str, step_id: str, *, lease: Optional[str],
                 descriptor: Optional[str] = None, intent_id: Optional[str] = None,
                 result: Optional[str] = None, run_id: Optional[str] = None) -> Dict[str, Any]:
    run_dir = state.discover_run(repo, run_id)
    resolved = wfconfig.resolve(repo)
    with state.locked_run(run_dir):
        manifest = state.load_manifest(run_dir)
        state_doc = state.load_state(run_dir)
        j, _ = _open_journal(run_dir, manifest["run_id"])
        state_doc = _sync_state_from_journal(run_dir, j, state_doc)
        new_lease, taken = _assert_lease(manifest, lease, _ttl(resolved))
        manifest["lease"] = new_lease
        st = state_doc["steps"].get(step_id) or {}
        if taken:
            ev = _new_event(j, manifest["run_id"], "lease_taken", taken)
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
        if action == "intent":
            iid = secrets.token_hex(8)
            desc = descriptor or "{}"
            dig = artifacts.digest_bytes(desc.encode("utf-8"))
            ev = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="external_intent",
                data={"intent_id": iid, "descriptor_digest": dig},
                prev_digest=j.last_line_digest, step_id=step_id, attempt=st.get("attempt") or 1,
            )
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
            state.write_state(run_dir, state_doc)
            state.write_manifest(run_dir, manifest, heartbeat=True)
            return {"ok": True, "intent_id": iid}
        if action == "outcome":
            if not intent_id or result not in ("ok", "failed", "unknown"):
                raise RuntimeErr("E_USAGE", "outcome needs --intent and --result ok|failed|unknown",
                                 "see workflow.py external --help")
            ev = journal.build_event(
                run_id=manifest["run_id"], seq=j.last_seq + 1, event_type="external_outcome",
                data={"intent_id": intent_id, "result": result},
                prev_digest=j.last_line_digest, step_id=step_id, attempt=st.get("attempt") or 1,
            )
            j.append(ev)
            state_doc = machine.reduce_event(state_doc, ev)
            state.write_state(run_dir, state_doc)
            state.write_manifest(run_dir, manifest, heartbeat=True)
            return {"ok": True, "intent_id": intent_id, "result": result}
        raise RuntimeErr("E_USAGE", f"unknown external action {action}", "use intent or outcome")


RUNTIME_COMMANDS = (
    "init", "admit", "start", "finish", "fail", "block", "transition", "rework",
    "decide", "external", "complete", "resume", "reconcile", "cancel", "status",
    "repair", "migrate",
)


def add_cli(parser: Any) -> None:
    cmd = parser.prog.split()[-1] if getattr(parser, "prog", None) else ""
    parser.set_defaults(runtime_cmd=cmd)
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--repo", default=None, help="repository root (default: cwd)")
    parser.add_argument("--run", dest="run_id", default=None, help="run id")
    parser.add_argument("--lease", default=None, help="lease token from init/resume")
    parser.add_argument("--idempotency-key", default=None)
    if cmd == "init":
        parser.add_argument("--plan", required=True)
        parser.add_argument("--tier", default=None)
        parser.add_argument("--set", dest="sets", action="append", default=[], metavar="KEY=VALUE")
    elif cmd in ("admit", "start", "finish", "fail", "block"):
        parser.add_argument("step")
        if cmd == "admit":
            parser.add_argument("--role", default=None)
        if cmd == "start":
            parser.add_argument("--agent-id", default=None)
            parser.add_argument("--agent-type", default=None)
        if cmd == "finish":
            parser.add_argument("--output", required=True)
            parser.add_argument("--followup", action="store_true")
        if cmd in ("fail", "block"):
            parser.add_argument("--reason", required=True)
    elif cmd == "transition":
        parser.add_argument("--to", required=True, choices=["rework", "awaiting_human"])
        parser.add_argument("--reason", default="")
    elif cmd == "rework":
        parser.add_argument("--plan", required=True)
    elif cmd == "decide":
        parser.add_argument("option")
        parser.add_argument("--confirm", action="store_true")
        parser.add_argument("--note", default=None)
    elif cmd == "external":
        parser.add_argument("action", choices=["intent", "outcome"])
        parser.add_argument("step")
        parser.add_argument("--descriptor", default=None)
        parser.add_argument("--intent", dest="intent_id", default=None)
        parser.add_argument("--result", choices=["ok", "failed", "unknown"], default=None)
    elif cmd == "resume":
        parser.add_argument("run_pos", nargs="?", default=None)
        parser.add_argument("--force", action="store_true")
    elif cmd == "cancel":
        parser.add_argument("--reason", default="")
    elif cmd == "status":
        parser.add_argument("run_pos", nargs="?", default=None)
        parser.add_argument("--drift", action="store_true")
    elif cmd == "repair":
        parser.add_argument("--truncate-to", type=int, required=True)
        parser.add_argument("--confirm", action="store_true")
    elif cmd == "migrate":
        parser.add_argument("run_pos", nargs="?", default=None)
        parser.add_argument("--dry-run", action="store_true")


def run_cli(args: Any) -> int:
    ensure_run_kinds()
    as_json = bool(getattr(args, "json", False))
    cmd = getattr(args, "runtime_cmd", None) or getattr(args, "group", None)
    try:
        repo = _repo(getattr(args, "repo", None))
        result = _dispatch(cmd, args, repo)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return EXIT_OK
    except RuntimeErr as err:
        print(f"error: {err.code}: {err.message}\nfix: {err.fix}", file=sys.stderr)
        if as_json:
            print(json.dumps({"error": err.as_dict()}, ensure_ascii=False))
        return err.exit_code
    except wfconfig.ConfigError as err:
        print(f"error: {err.code}: {err.message}\nfix: {err.fix}", file=sys.stderr)
        if as_json:
            print(json.dumps({"error": {"code": err.code, "message": err.message, "fix": err.fix}},
                             ensure_ascii=False))
        return EXIT_REJECTED


def _dispatch(cmd: str, args: Any, repo: Path) -> Dict[str, Any]:
    run_id = getattr(args, "run_id", None) or getattr(args, "run_pos", None)
    lease = getattr(args, "lease", None)
    if cmd == "init":
        return cmd_init(repo, Path(args.plan), tier=args.tier, sets=getattr(args, "sets", None),
                        idempotency_key=getattr(args, "idempotency_key", None))
    if cmd == "admit":
        return cmd_admit(repo, args.step, lease=lease, run_id=run_id, role=getattr(args, "role", None),
                         idempotency_key=getattr(args, "idempotency_key", None))
    if cmd == "start":
        return cmd_start(repo, args.step, lease=lease, run_id=run_id,
                         agent_id=getattr(args, "agent_id", None),
                         agent_type=getattr(args, "agent_type", None))
    if cmd == "finish":
        return cmd_finish(repo, args.step, lease=lease, output=args.output, run_id=run_id,
                          followup=getattr(args, "followup", False))
    if cmd == "fail":
        return cmd_fail(repo, args.step, lease=lease, reason=args.reason, run_id=run_id)
    if cmd == "block":
        return cmd_block(repo, args.step, lease=lease, reason=args.reason, run_id=run_id)
    if cmd == "transition":
        return cmd_transition(repo, args.to, lease=lease, reason=getattr(args, "reason", ""), run_id=run_id)
    if cmd == "rework":
        return cmd_rework(repo, Path(args.plan), lease=lease, run_id=run_id)
    if cmd == "decide":
        return cmd_decide(repo, args.option, lease=lease, run_id=run_id,
                          confirm=getattr(args, "confirm", False), note=getattr(args, "note", None))
    if cmd == "external":
        return cmd_external(repo, args.action, args.step, lease=lease, run_id=run_id,
                            descriptor=getattr(args, "descriptor", None),
                            intent_id=getattr(args, "intent_id", None),
                            result=getattr(args, "result", None))
    if cmd == "complete":
        return cmd_complete(repo, lease=lease, run_id=run_id)
    if cmd == "resume":
        return cmd_resume(repo, run_id, lease=lease, force=getattr(args, "force", False))
    if cmd == "reconcile":
        return cmd_reconcile(repo, lease=lease, run_id=run_id)
    if cmd == "cancel":
        return cmd_cancel(repo, lease=lease, reason=getattr(args, "reason", ""), run_id=run_id)
    if cmd == "status":
        return cmd_status(repo, run_id, drift=getattr(args, "drift", False))
    if cmd == "repair":
        return cmd_repair(repo, lease=lease, truncate_to=args.truncate_to,
                          confirm=getattr(args, "confirm", False), run_id=run_id)
    if cmd == "migrate":
        return cmd_migrate_run(repo, run_id, lease=lease, dry_run=getattr(args, "dry_run", False))
    raise RuntimeErr("E_USAGE", f"unknown runtime command {cmd}", "see workflow.py --help")
