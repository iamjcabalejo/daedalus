"""Table-driven state machine, reducers and completion gates (daedalus-hardening-p1c §3.5–3.6).

Four tier tables for `feature` runs. `ready` is reachable only through `complete`. Reducers are pure so
replaying the journal rebuilds state.json byte-identically (aside from validated defaults).
"""
from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

# ----- reason codes -----
E_TRANSITION_INVALID = "E_TRANSITION_INVALID"
E_ADMIT_PHASE = "E_ADMIT_PHASE"
E_ADMIT_ORDER = "E_ADMIT_ORDER"
E_ADMIT_ACTIVE = "E_ADMIT_ACTIVE"
E_ARTIFACT_DIVERGED = "E_ARTIFACT_DIVERGED"
E_DRIFT_SOURCE = "E_DRIFT_SOURCE"
E_RUN_TERMINAL = "E_RUN_TERMINAL"
E_NEEDS_DECISION = "E_NEEDS_DECISION"
E_UNSUPPORTED_IN_VERSION = "E_UNSUPPORTED_IN_VERSION"
E_COMPLETE_STEPS_OPEN = "E_COMPLETE_STEPS_OPEN"
E_COMPLETE_BLOCKED_ENV = "E_COMPLETE_BLOCKED_ENV"
E_COMPLETE_CRITICAL_OPEN = "E_COMPLETE_CRITICAL_OPEN"
E_COMPLETE_TESTS_FAILING = "E_COMPLETE_TESTS_FAILING"
E_COMPLETE_AC_UNCOVERED = "E_COMPLETE_AC_UNCOVERED"
E_COMPLETE_REVIEW_STALE = "E_COMPLETE_REVIEW_STALE"
E_COMPLETE_TESTS_STALE = "E_COMPLETE_TESTS_STALE"
E_COMPLETE_QA_STALE = "E_COMPLETE_QA_STALE"
E_COMPLETE_SCOPE_UNDECIDED = "E_COMPLETE_SCOPE_UNDECIDED"
E_COMPLETE_APPROVAL_MISSING = "E_COMPLETE_APPROVAL_MISSING"
E_COMPLETE_DRIFT = "E_COMPLETE_DRIFT"

PHASES = (
    "planned", "implementing", "testing", "reviewing", "rework", "qa", "verifying",
    "awaiting_human", "ready", "cancelled",
)
TERMINAL = frozenset({"ready", "cancelled"})
TIERS = ("trivial", "standard", "full", "critical")
TIER_RANK = {"trivial": 0, "standard": 1, "full": 2, "critical": 3}

# Edge: (from_phase, event_key) -> list of (guard_name, to_phase)
# event_key examples: admit:implement, finish:implement, finish:test, complete, cancel, decide, rework, transition:rework

GuardFn = Callable[[Dict[str, Any], Dict[str, Any]], bool]


class TransitionError(Exception):
    def __init__(self, code: str, message: str, fix: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.fix = fix

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "fix": self.fix}


def _step(state: Dict[str, Any], step_id: str) -> Dict[str, Any]:
    steps = state.setdefault("steps", {})
    if step_id not in steps:
        steps[step_id] = {
            "step_id": step_id, "status": "pending", "attempt": 0, "role": None,
            "agent_id": None, "agent_type": None, "round": 0, "block_reason": None,
            "fail_reason": None, "checkpoint": None, "handoff": None, "evidence_id": None,
            "input_fingerprint": None, "write_scope": [], "changed_count": None,
            "out_of_scope_count": None, "opened_at": None, "runnable": [], "untrusted": [],
        }
    return steps[step_id]


def _finish_verdict_failed(verdict: Any, critical_count: int = 0) -> bool:
    """True when a finish event should leave the step `failed` (re-admittable) rather than `done`."""
    if critical_count > 0:
        return True
    if verdict is None:
        return False
    return str(verdict).lower() in ("fail", "failed")


def _running_steps(state: Dict[str, Any]) -> List[str]:
    return [sid for sid, st in (state.get("steps") or {}).items() if st.get("status") == "running"]


def _layers(state: Dict[str, Any]) -> List[str]:
    return list(state.get("layers") or [])


def _implement_ids(state: Dict[str, Any]) -> List[str]:
    return [f"implement:{layer}" for layer in _layers(state)]


def _first_pending_layer(state: Dict[str, Any]) -> Optional[str]:
    for layer in _layers(state):
        sid = f"implement:{layer}"
        st = _step(state, sid)
        if st.get("status") not in ("done", "blocked"):
            return layer
    return None


def _all_layers_done(state: Dict[str, Any]) -> bool:
    return all(_step(state, sid).get("status") in ("done", "blocked") for sid in _implement_ids(state))


def _earlier_layers_done(state: Dict[str, Any], layer: str) -> bool:
    for candidate in _layers(state):
        if candidate == layer:
            return True
        if _step(state, f"implement:{candidate}").get("status") not in ("done", "blocked"):
            return False
    return False


# ----- guards -----

def g_true(_state: Dict[str, Any], _ctx: Dict[str, Any]) -> bool:
    return True


def g_first_pending_layer(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    layer = ctx.get("layer")
    return layer is not None and _first_pending_layer(state) == layer and not _running_steps(state)


def g_admit_next_layer(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    layer = ctx.get("layer")
    if layer is None or _running_steps(state):
        return False
    return _earlier_layers_done(state, layer) and _step(state, f"implement:{layer}").get("status") != "done"


def g_layers_pending(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """True when finishing this implement step still leaves other layers open."""
    return not g_layers_done(state, ctx)


def g_layers_done(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """True when this finish completes the last open implement layer (step still `running`)."""
    finishing = ctx.get("step_id")
    for sid in _implement_ids(state):
        if sid == finishing:
            continue
        if _step(state, sid).get("status") not in ("done", "blocked"):
            return False
    return finishing is not None and finishing.startswith("implement:")


def g_test_pass(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") == "pass" and not ctx.get("blocked_rerun")


def g_test_blocked(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") == "blocked"


def g_test_fail(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") == "fail"


def g_review_critical(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return int(ctx.get("critical_count") or 0) > 0


def g_review_to_qa(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return int(ctx.get("critical_count") or 0) == 0 and bool(state.get("ui_required"))


def g_review_to_verifying(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return int(ctx.get("critical_count") or 0) == 0 and not bool(state.get("ui_required"))


def g_qa_fail(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") == "FAIL"


def g_qa_pass(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") in ("PASS", "N/A", "pass", "n/a")


def g_qa_blocked(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("verdict") in ("BLOCKED", "blocked")


def g_rework_under_cap(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    # P1: always under cap (PF-6); P2 implements the budget module.
    return not bool(ctx.get("cap_reached"))


def g_rework_cap(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return bool(ctx.get("cap_reached"))


def g_rework_layer(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    layer = ctx.get("layer")
    allowed = ctx.get("rework_layers") or state.get("layers") or []
    return layer in allowed and not _running_steps(state)


def g_complete_ok(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("complete_ok") is True


def g_complete_stale(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("complete_target") in ("testing", "reviewing", "qa")


def g_complete_rework(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("complete_target") == "rework"


def g_complete_human(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("complete_target") == "awaiting_human"


def g_decide_rerun_blocked(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return ctx.get("option") == "rerun_blocked" and bool(state.get("blocked"))


def g_admit_blocked_step(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    step_id = ctx.get("step_id")
    if not step_id:
        return False
    return _step(state, step_id).get("status") == "blocked" and not _running_steps(state)


def g_admit_phase_step(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """First (or retry-after-failed) admit of the step that belongs to the current phase."""
    step_id = ctx.get("step_id")
    if not step_id or _running_steps(state):
        return False
    status = _step(state, step_id).get("status")
    return status in ("pending", "failed")


def g_blocked_rerun_pass_unchanged(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return bool(ctx.get("blocked_rerun")) and ctx.get("verdict") == "pass" and bool(ctx.get("tree_unchanged"))


def g_blocked_rerun_pass_changed(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return bool(ctx.get("blocked_rerun")) and ctx.get("verdict") == "pass" and not bool(ctx.get("tree_unchanged"))


def g_blocked_rerun_blocked_again(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    return bool(ctx.get("blocked_rerun")) and ctx.get("verdict") == "blocked"


def g_decide_option(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    pending = state.get("pending_decision") or {}
    option = ctx.get("option")
    return option in (pending.get("options") or []) and option != "rerun_blocked"


def g_critical_scan_done(state: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    if state.get("tier") != "critical":
        return True
    return _step(state, "scan").get("status") in ("done", "blocked")


GUARDS: Dict[str, GuardFn] = {
    "true": g_true,
    "first_pending_layer": g_first_pending_layer,
    "admit_next_layer": g_admit_next_layer,
    "layers_pending": g_layers_pending,
    "layers_done": g_layers_done,
    "test_pass": g_test_pass,
    "test_blocked": g_test_blocked,
    "test_fail": g_test_fail,
    "review_critical": g_review_critical,
    "review_to_qa": g_review_to_qa,
    "review_to_verifying": g_review_to_verifying,
    "qa_fail": g_qa_fail,
    "qa_pass": g_qa_pass,
    "qa_blocked": g_qa_blocked,
    "rework_under_cap": g_rework_under_cap,
    "rework_cap": g_rework_cap,
    "rework_layer": g_rework_layer,
    "complete_ok": g_complete_ok,
    "complete_stale": g_complete_stale,
    "complete_rework": g_complete_rework,
    "complete_human": g_complete_human,
    "decide_rerun_blocked": g_decide_rerun_blocked,
    "admit_blocked_step": g_admit_blocked_step,
    "admit_phase_step": g_admit_phase_step,
    "blocked_rerun_pass_unchanged": g_blocked_rerun_pass_unchanged,
    "blocked_rerun_pass_changed": g_blocked_rerun_pass_changed,
    "blocked_rerun_blocked_again": g_blocked_rerun_blocked_again,
    "decide_option": g_decide_option,
    "critical_scan_done": g_critical_scan_done,
}


def _edge(frm: str, event: str, guard: str, to: str) -> Tuple[str, str, str, str]:
    return (frm, event, guard, to)


def _standard_edges() -> List[Tuple[str, str, str, str]]:
    return [
        _edge("planned", "admit:implement", "first_pending_layer", "implementing"),
        _edge("implementing", "admit:implement", "admit_next_layer", "implementing"),
        _edge("implementing", "finish:implement", "layers_pending", "implementing"),
        _edge("implementing", "finish:implement", "layers_done", "testing"),
        _edge("testing", "admit:test", "admit_phase_step", "testing"),
        _edge("testing", "admit:test", "admit_blocked_step", "testing"),
        _edge("testing", "finish:test", "test_pass", "reviewing"),
        _edge("testing", "finish:test", "test_blocked", "reviewing"),
        _edge("testing", "finish:test", "test_fail", "rework"),
        _edge("testing", "finish:test", "blocked_rerun_pass_unchanged", "return_to"),
        _edge("testing", "finish:test", "blocked_rerun_pass_changed", "reviewing"),
        _edge("testing", "finish:test", "blocked_rerun_blocked_again", "return_to"),
        _edge("reviewing", "admit:review", "admit_phase_step", "reviewing"),
        _edge("reviewing", "admit:scan", "admit_phase_step", "reviewing"),
        _edge("reviewing", "finish:review", "review_critical", "rework"),
        _edge("reviewing", "finish:review", "review_to_qa", "qa"),
        _edge("reviewing", "finish:review", "review_to_verifying", "verifying"),
        _edge("reviewing", "finish:scan", "critical_scan_done", "reviewing"),
        _edge("qa", "admit:qa", "admit_phase_step", "qa"),
        _edge("qa", "admit:qa", "admit_blocked_step", "qa"),
        _edge("qa", "finish:qa", "qa_fail", "rework"),
        _edge("qa", "finish:qa", "qa_pass", "verifying"),
        _edge("qa", "finish:qa", "qa_blocked", "awaiting_human"),
        _edge("rework", "rework", "rework_under_cap", "rework"),
        _edge("rework", "rework", "rework_cap", "awaiting_human"),
        _edge("rework", "admit:implement", "rework_layer", "implementing"),
        _edge("verifying", "complete", "complete_ok", "ready"),
        _edge("verifying", "complete", "complete_stale", "stale_phase"),
        _edge("verifying", "complete", "complete_rework", "rework"),
        _edge("verifying", "complete", "complete_human", "awaiting_human"),
        _edge("awaiting_human", "decide", "decide_rerun_blocked", "blocked_phase"),
        _edge("awaiting_human", "decide", "decide_option", "decide_target"),
        _edge("testing", "transition:rework", "true", "rework"),
        _edge("reviewing", "transition:rework", "true", "rework"),
        _edge("qa", "transition:rework", "true", "rework"),
        _edge("verifying", "transition:rework", "true", "rework"),
        _edge("planned", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("implementing", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("testing", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("reviewing", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("rework", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("qa", "transition:awaiting_human", "true", "awaiting_human"),
        _edge("verifying", "transition:awaiting_human", "true", "awaiting_human"),
    ]


def _trivial_edges() -> List[Tuple[str, str, str, str]]:
    # testing → verifying on finish test [pass]; reviewing/qa unreachable
    base = [e for e in _standard_edges() if e[0] not in ("reviewing", "qa")
            and e[3] not in ("qa", "reviewing")
            and not (e[0] == "testing" and e[1] == "finish:test" and e[2] == "test_pass")]
    base.append(_edge("testing", "finish:test", "test_pass", "verifying"))
    base.append(_edge("testing", "finish:test", "test_blocked", "verifying"))
    return base


def _full_edges() -> List[Tuple[str, str, str, str]]:
    return list(_standard_edges())


def _critical_edges() -> List[Tuple[str, str, str, str]]:
    edges = list(_standard_edges())
    # reviewing stays until scan is done — encoded via guard on finish:review
    return edges


TABLES: Dict[str, List[Tuple[str, str, str, str]]] = {
    "trivial": _trivial_edges(),
    "standard": _standard_edges(),
    "full": _full_edges(),
    "critical": _critical_edges(),
}


def all_edges(tier: str) -> List[Tuple[str, str, str, str]]:
    return list(TABLES[tier])


def golden_edge_lines(tier: str = "standard") -> List[str]:
    """Human-reviewed allowed edges as `from|event|guard|to` lines."""
    return [f"{frm}|{event}|{guard}|{to}" for frm, event, guard, to in TABLES[tier]]


def resolve_tier(declared: Optional[str], security: Optional[str] = None) -> str:
    """P1 tier: max(standard, declared, critical if security); refuse trivial at init (PF-9)."""
    if declared == "trivial":
        raise TransitionError(
            E_UNSUPPORTED_IN_VERSION,
            "declared Tier: trivial is unsupported until P3's classifier exists",
            "declare Tier: auto or standard; trivial runs need P3's classifier",
        )
    computed = "standard"
    if security and str(security).lower() == "critical":
        computed = "critical"
    declared_norm = "standard" if not declared or declared in ("auto", "") else declared
    if declared_norm not in TIER_RANK:
        raise TransitionError(E_UNSUPPORTED_IN_VERSION, f"unknown tier {declared!r}",
                              "use auto, standard, full or critical")
    return computed if TIER_RANK[computed] >= TIER_RANK[declared_norm] else declared_norm


def event_key(kind: str, step_id: Optional[str] = None, to: Optional[str] = None) -> str:
    if kind == "admit" and step_id:
        if step_id.startswith("implement:"):
            return "admit:implement"
        return f"admit:{step_id}"
    if kind == "finish" and step_id:
        if step_id.startswith("implement:"):
            return "finish:implement"
        return f"finish:{step_id}"
    if kind == "transition" and to:
        return f"transition:{to}"
    return kind


def resolve_target(to: str, state: Dict[str, Any], ctx: Dict[str, Any]) -> str:
    if to == "return_to":
        return state.get("return_to") or "verifying"
    if to == "stale_phase":
        return ctx.get("complete_target") or "verifying"
    if to == "blocked_phase":
        blocked = state.get("blocked") or []
        if blocked:
            return blocked[0].get("phase") or "testing"
        return "testing"
    if to == "decide_target":
        pending = state.get("pending_decision") or {}
        option = ctx.get("option")
        if option == "abort":
            return "cancelled"
        if option == "adopt_baseline":
            return pending.get("resume_to") or "verifying"
        return pending.get("resume_to") or pending.get("target") or "verifying"
    return to


def transition(state: Dict[str, Any], kind: str, ctx: Optional[Dict[str, Any]] = None) -> Tuple[str, str, str]:
    """Apply one table lookup. Returns (from, to, guard). Raises TransitionError; does not mutate."""
    ctx = dict(ctx or {})
    phase = state.get("phase")
    if phase in TERMINAL:
        raise TransitionError(E_RUN_TERMINAL, f"run is {phase}", "start a new run; this one is finished")
    tier = state.get("tier") or "standard"
    key = event_key(kind, ctx.get("step_id"), ctx.get("to"))
    # cancel from any non-terminal
    if kind == "cancel":
        return phase, "cancelled", "true"
    edges = TABLES.get(tier) or TABLES["standard"]
    matched: List[Tuple[str, str, str]] = []
    for frm, event, guard, to in edges:
        if frm != phase or event != key:
            continue
        fn = GUARDS[guard]
        if fn(state, ctx):
            matched.append((guard, resolve_target(to, state, ctx), to))
    if not matched:
        raise TransitionError(
            E_TRANSITION_INVALID,
            f"no transition for phase={phase} event={key} tier={tier}",
            "check the step order and the run's current phase with `workflow.py status`",
        )
    guard, to, _raw = matched[0]
    return phase, to, guard


def apply_phase(state: Dict[str, Any], to: str) -> Dict[str, Any]:
    out = copy.deepcopy(state)
    out["phase"] = to
    return out


# ----- reducers (pure) -----

def reduce_event(state: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    """Pure reducer: apply one journal event to a state snapshot."""
    out = copy.deepcopy(state)
    out["seq"] = event["seq"]
    etype = event["type"]
    data = event.get("data") or {}
    step_id = event.get("step_id")
    attempt = event.get("attempt")

    if etype == "run_initialized":
        out["phase"] = "planned"
        out["tier"] = data.get("tier") or out.get("tier")
        if data.get("layers"):
            out["layers"] = list(data["layers"])
    elif etype == "state_transitioned":
        out["phase"] = data.get("to") or out["phase"]
    elif etype == "step_admitted" and step_id:
        st = _step(out, step_id)
        st["status"] = "running"
        st["attempt"] = data.get("attempt") or (st.get("attempt") or 0) + 1
        st["input_fingerprint"] = data.get("input_fingerprint")
        st["checkpoint"] = data.get("checkpoint")
        st["role"] = event.get("role")
        st["opened_at"] = event.get("ts")
        if "phase" in data:
            out["phase"] = data["phase"]
    elif etype == "step_started" and step_id:
        st = _step(out, step_id)
        st["agent_id"] = data.get("agent_id")
        st["agent_type"] = data.get("agent_type")
    elif etype == "step_finished" and step_id:
        st = _step(out, step_id)
        verdict = data.get("verdict")
        critical_count = int(data.get("critical_count") or 0)
        if verdict == "blocked":
            st["status"] = "blocked"
            st["block_reason"] = "env:test-report"
        elif _finish_verdict_failed(verdict, critical_count):
            # Failing gate finishes stay re-admittable (g_admit_phase_step allows pending|failed).
            st["status"] = "failed"
        else:
            st["status"] = "done"
        st["handoff"] = data.get("handoff")
        st["changed_count"] = data.get("changed_count")
        st["out_of_scope_count"] = data.get("out_of_scope_count")
        st["checkpoint"] = data.get("checkpoint") or st.get("checkpoint")
        if data.get("post_fingerprint"):
            out["last_post_fingerprint"] = {"overall": data["post_fingerprint"], "roots": {}}
        if data.get("out_of_scope_count"):
            pending = list(out.get("out_of_scope_pending") or [])
            pending.append({
                "step_id": step_id, "attempt": st.get("attempt") or attempt or 1,
                "count": data["out_of_scope_count"], "checkpoint": st.get("checkpoint") or "",
            })
            out["out_of_scope_pending"] = pending
    elif etype == "step_failed" and step_id:
        st = _step(out, step_id)
        st["status"] = "failed"
        st["fail_reason"] = data.get("code")
    elif etype == "step_blocked" and step_id:
        st = _step(out, step_id)
        st["status"] = "blocked"
        st["block_reason"] = data.get("reason")
        blocked = [b for b in (out.get("blocked") or []) if b.get("step_id") != step_id]
        blocked.append({"step_id": step_id, "reason": data.get("reason") or "", "phase": out.get("phase")})
        out["blocked"] = blocked
    elif etype == "step_interrupted" and step_id:
        _step(out, step_id)["status"] = "interrupted"
    elif etype == "step_reconciling" and step_id:
        _step(out, step_id)["status"] = "reconciling"
    elif etype == "step_reconciled" and step_id:
        outcome = data.get("outcome") or "failed"
        st = _step(out, step_id)
        if outcome in ("continue", "keep_for_human"):
            st["status"] = "failed"
        elif outcome == "discard_partial":
            st["status"] = "pending"
            st["attempt"] = max(0, (st.get("attempt") or 1) - 0)  # keep attempt count; next admit increments
        elif outcome == "finished":
            st["status"] = "done"
        elif outcome == "rerun":
            st["status"] = "pending"
        elif outcome == "failed":
            st["status"] = "failed"
        else:
            st["status"] = "pending"
    elif etype == "rework_attached":
        out["round"] = data.get("round") or (out.get("round") or 0) + 1
        if data.get("layers"):
            out["layers"] = list(dict.fromkeys(list(out.get("layers") or []) + list(data["layers"])))
            for layer in data["layers"]:
                sid = f"implement:{layer}"
                st = _step(out, sid)
                if st.get("status") == "done":
                    st["status"] = "pending"
        # Gate steps must reopen so finish(fail) → rework → implement → admit test works (c006deb-1).
        for sid in ("test", "review", "scan", "qa"):
            st = _step(out, sid)
            if st.get("status") in ("done", "failed", "blocked"):
                st["status"] = "pending"
    elif etype == "decision_requested":
        out["pending_decision"] = {
            "kind": data.get("kind"),
            "options": list(data.get("options") or []),
            "resume_to": data.get("resume_to"),
            "message": data.get("kind") or "",
            "context": {},
        }
    elif etype == "decision_recorded":
        option = data.get("option")
        if option == "rerun_blocked":
            out["blocked"] = []
            out["return_to"] = (out.get("pending_decision") or {}).get("resume_to") or out.get("return_to")
        if option == "accept_scope":
            out["out_of_scope_pending"] = []
        if option == "defer_ac":
            ac = ((out.get("pending_decision") or {}).get("context") or {}).get("ac")
            if ac:
                deferred = list(out.get("ac_deferred") or [])
                if ac not in deferred:
                    deferred.append(ac)
                out["ac_deferred"] = deferred
        out["pending_decision"] = None
    elif etype == "evidence_recorded":
        eid = data.get("evidence_id")
        if eid:
            ids = list(out.get("evidence_ids") or [])
            ids.append(eid)
            out["evidence_ids"] = ids
            if step_id:
                _step(out, step_id)["evidence_id"] = eid
    elif etype == "evidence_invalidated":
        inv = list(out.get("invalidated_evidence") or [])
        inv.extend(data.get("ids") or [])
        out["invalidated_evidence"] = inv
    elif etype == "baseline_adopted":
        if data.get("fingerprint"):
            out["last_post_fingerprint"] = {"overall": data["fingerprint"], "roots": {}}
    elif etype == "external_intent" and step_id:
        intents = list(out.get("external_intents") or [])
        intents.append({
            "intent_id": data.get("intent_id"),
            "step_id": step_id,
            "attempt": attempt or _step(out, step_id).get("attempt") or 1,
            "outcome": None,
        })
        out["external_intents"] = intents
    elif etype == "external_outcome":
        intents = []
        for item in out.get("external_intents") or []:
            if item.get("intent_id") == data.get("intent_id"):
                item = dict(item, outcome=data.get("result"))
            intents.append(item)
        out["external_intents"] = intents
    elif etype == "run_completed":
        out["phase"] = "ready"
        if data.get("fingerprint"):
            out["last_post_fingerprint"] = {"overall": data["fingerprint"], "roots": {}}
    elif etype == "run_cancelled":
        out["phase"] = "cancelled"
    # journal_repaired / lease_taken / drift_detected / completion_refused / run_migrated / state_rebuilt:
    # informational; seq already updated.
    return out


def empty_initial_state(run_id: str, tier: str = "standard") -> Dict[str, Any]:
    from . import state as store
    return store.initial_state(run_id, tier, [])


# ----- completion gates -----

GateResult = Tuple[Optional[str], Optional[str], Optional[str]]  # code, fix_phase_or_None, message


def evaluate_gates(state: Dict[str, Any], ctx: Dict[str, Any]) -> GateResult:
    """Run G1–G12 in order. Returns (None, None, None) on success, else (code, target, message)."""
    tier = state.get("tier") or "standard"
    steps = state.get("steps") or {}

    def status(sid: str) -> str:
        return (steps.get(sid) or {}).get("status") or "pending"

    # G1 required steps
    required: List[str] = list(_implement_ids(state)) + ["test"]
    if tier in ("standard", "full", "critical"):
        required.append("review")
    if tier == "critical":
        required.extend(["scan", "approve"])
    if state.get("ui_required"):
        required.append("qa")
    for sid in required:
        if sid == "approve":
            continue  # G10
        if status(sid) not in ("done", "blocked"):
            phase = _phase_for_step(sid)
            return E_COMPLETE_STEPS_OPEN, phase, f"step {sid} has not been attempted to an end"

    # G2 blocked env
    blocked = [b for b in (state.get("blocked") or []) if b]
    # also steps with status blocked
    for sid, st in steps.items():
        if st.get("status") == "blocked" and not any(b.get("step_id") == sid for b in blocked):
            blocked.append({"step_id": sid, "reason": st.get("block_reason") or "env", "phase": _phase_for_step(sid)})
    if blocked:
        return E_COMPLETE_BLOCKED_ENV, "awaiting_human", f"blocked step(s): {', '.join(b['step_id'] for b in blocked)}"

    # G3 critical open
    if int(ctx.get("critical_count") or 0) > 0:
        return E_COMPLETE_CRITICAL_OPEN, "rework", "latest review still has critical or important findings"

    # G4 tests
    if ctx.get("test_verdict") != "pass":
        return E_COMPLETE_TESTS_FAILING, "rework", "latest test report verdict is not pass"

    # G5 AC coverage (qualified ids)
    uncovered = ctx.get("uncovered_acs") or []
    if uncovered:
        return E_COMPLETE_AC_UNCOVERED, "rework", f"uncovered AC: {', '.join(uncovered[:5])}"

    # G6–G8 freshness
    if ctx.get("review_stale"):
        return E_COMPLETE_REVIEW_STALE, "reviewing", "review evidence is stale"
    if ctx.get("test_stale"):
        return E_COMPLETE_TESTS_STALE, "testing", "test evidence is stale"
    if state.get("ui_required") and ctx.get("qa_stale"):
        return E_COMPLETE_QA_STALE, "qa", "QA evidence is stale or missing"
    if state.get("ui_required") and ctx.get("qa_verdict") == "FAIL":
        return E_COMPLETE_QA_STALE, "rework", "QA verdict is FAIL"

    # G9 scope
    if state.get("out_of_scope_pending"):
        return E_COMPLETE_SCOPE_UNDECIDED, "awaiting_human", "out-of-scope changes need accept_scope"

    # G10 critical approve
    if tier == "critical" and not ctx.get("approved"):
        return E_COMPLETE_APPROVAL_MISSING, "awaiting_human", "critical tier needs an approve decision"

    # G11 journal — checked by caller before gates when chain fails

    # G12 drift
    if ctx.get("unresolved_drift"):
        return E_COMPLETE_DRIFT, "awaiting_human", "unresolved source or digest drift"

    return None, None, None


def _phase_for_step(step_id: str) -> str:
    if step_id.startswith("implement:"):
        return "implementing"
    return {
        "test": "testing",
        "review": "reviewing",
        "scan": "reviewing",
        "qa": "qa",
        "approve": "awaiting_human",
    }.get(step_id, "verifying")


def completion_status(state: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Shape for `status --json` → completion (P2 Stop hook)."""
    if state.get("phase") == "ready":
        return {"state": "ready", "eligible": True, "blocking": []}
    if state.get("phase") == "cancelled":
        return {"state": "cancelled", "eligible": False, "blocking": [E_RUN_TERMINAL]}
    if state.get("phase") != "verifying":
        return {"state": state.get("phase"), "eligible": False,
                "blocking": ["E_COMPLETE_NOT_VERIFYING"]}
    code, _target, _msg = evaluate_gates(state, ctx)
    if code is None:
        return {"state": "verifying", "eligible": True, "blocking": []}
    return {"state": "verifying", "eligible": False, "blocking": [code]}
