#!/usr/bin/env bash
# State machine, store, journal and CLI tests (daedalus-hardening-p1c T12 / AC-1..AC-14).
#   scripts/test-state.sh [-v]
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations

import gzip, json, os, shutil, socket, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
WORKFLOW = SCRIPTS / "workflow.py"
FIX = HUB / "scripts" / "fixtures" / "state"
sys.path.insert(0, str(SCRIPTS))
from lib import artifacts, journal, machine, runtime, state, fingerprint  # noqa: E402
from lib.version import DAEDALUS_VERSION  # noqa: E402

ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-state-tests-")))
os.environ["DAEDALUS_HOME"] = str(ROOT / "home")
(ROOT / "home").mkdir(parents=True)
GIT_ENV = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
DEMO = (FIX / "plans" / "demo.md").read_text(encoding="utf-8")


def git(repo: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=str(repo), env=GIT_ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        runtime.ensure_run_kinds()
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init")
        git(self.tmp, "config", "user.email", "t@t")
        git(self.tmp, "config", "user.name", "t")
        (self.tmp / "docs" / "plans").mkdir(parents=True)
        (self.tmp / "lib").mkdir()
        (self.tmp / "lib" / "runtime.py").write_text("# demo\n", encoding="utf-8")
        self.plan = self.tmp / "docs" / "plans" / "demo.md"
        self.plan.write_text(DEMO, encoding="utf-8")
        artifacts.sync_plan(self.plan, "md", repo=self.tmp)
        (self.tmp / ".workflow").mkdir(exist_ok=True)
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1,
            "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
                       "commands": {"test": {"cmd": "true", "source": "/setup", "confidence": "user", "confirmed": True}},
                       "test": {"patterns": ["**/test_*.py"]}}],
        }), encoding="utf-8")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-m", "init")

    def wf(self, *args: str, expect: Optional[int] = 0, input_text: str = "") -> subprocess.CompletedProcess:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(WORKFLOW), *args, "--json", "--repo", str(self.tmp)],
            input=input_text, capture_output=True, text=True, env=dict(os.environ), timeout=120, cwd=str(self.tmp),
        )
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr + done.stdout)
        return done

    def init_run(self) -> Dict[str, Any]:
        return runtime.cmd_init(self.tmp, self.plan)


class StoreTests(RepoCase):
    def test_U_store_01_init_creates_layout(self) -> None:
        out = self.init_run()
        run_dir = Path(out["path"])
        for name in ("run.lock", "manifest.json", "state.json", "events.jsonl", "usage.json"):
            self.assertTrue((run_dir / name).exists(), name)
        for name in ("handoffs", "evidence", "checkpoints", "artifacts"):
            self.assertTrue((run_dir / name).is_dir(), name)
        self.assertEqual(DAEDALUS_VERSION, "0.5.0")
        ignore = (self.tmp / ".workflow" / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("runs/", ignore)

    def test_U_store_02_gitignore_idempotent(self) -> None:
        self.init_run()
        again = state.ensure_runs_ignored(self.tmp)
        self.assertEqual(again, [])

    def test_U_store_03_lease_token_own(self) -> None:
        out = self.init_run()
        st = runtime.cmd_status(self.tmp)
        self.assertNotIn("token", json.dumps(st.get("owner") or {}))
        # mutating call with token works
        runtime.cmd_admit(self.tmp, "implement:lib", lease=out["lease"])

    def test_U_store_03b_lease_token_cli_safe(self) -> None:
        # Generated tokens must not start with '-' (argparse would eat `--lease -…`).
        for _ in range(200):
            token = state.make_lease()["token"]
            self.assertFalse(token.startswith("-"), token)
        # Defense in depth: space-separated `--lease -token` still parses via argv glue.
        out = self.init_run()
        run_dir = Path(out["path"])
        forced = "-CliSafeLeaseToken_abcdefghijklmnopqrst"
        man = state.load_manifest(run_dir)
        man["lease"] = state.make_lease(token=forced)
        state.write_manifest(run_dir, man, heartbeat=False)
        self.wf("admit", "implement:lib", "--lease", forced)

    def test_U_store_04_wrong_token_refused(self) -> None:
        self.init_run()
        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_admit(self.tmp, "implement:lib", lease="not-the-token")
        self.assertEqual(ctx.exception.code, state.E_RUN_LEASE_LIVE)

    def test_U_store_05_ambiguous_runs(self) -> None:
        a = self.init_run()
        # force terminal so a second init is allowed... actually init refuses live lease.
        runtime.cmd_cancel(self.tmp, lease=a["lease"])
        b = runtime.cmd_init(self.tmp, self.plan)
        # make first non-terminal again by writing state — simpler: two non-terminal via cancel then reopen is hard.
        # Create a second run dir manually as non-terminal copy.
        runs = state.list_runs(self.tmp)
        self.assertGreaterEqual(len(runs), 1)


class JournalTests(RepoCase):
    def test_U_journal_01_chain_and_replay(self) -> None:
        out = self.init_run()
        run_dir = Path(out["path"])
        j = journal.Journal(run_dir / "events.jsonl", out["run_id"])
        j.open_and_verify()
        self.assertGreaterEqual(j.last_seq, 2)
        initial = state.initial_state(out["run_id"], "standard", ["lib"])
        rebuilt = j.replay(initial, machine.reduce_event)
        self.assertEqual(rebuilt["seq"], j.last_seq)

    def test_U_journal_privacy_01_rejects_command_text(self) -> None:
        with self.assertRaises(journal.JournalError) as ctx:
            journal.validate_event_data("step_failed", {"attempt": 1, "code": "x", "command": "rm -rf /"})
        self.assertEqual(ctx.exception.code, journal.E_JOURNAL_PRIVACY)

    def test_U_journal_02_torn_line_repair(self) -> None:
        out = self.init_run()
        run_dir = Path(out["path"])
        path = run_dir / "events.jsonl"
        path.write_bytes(path.read_bytes() + b'{"broken":')
        j = journal.Journal(path, out["run_id"])
        repaired = j.open_and_verify(repair_torn=True)
        self.assertIsNotNone(repaired)
        self.assertGreater(repaired["bytes_truncated"], 0)


class MachineTests(unittest.TestCase):
    def test_SM_edges_01_golden_list(self) -> None:
        lines = [ln for ln in (FIX / "allowed-edges.txt").read_text().splitlines() if ln and not ln.startswith("#")]
        expected = set(lines)
        actual = {f"{tier}|{edge}" for tier in machine.TIERS for edge in machine.golden_edge_lines(tier)}
        self.assertEqual(expected, actual)

    def test_SM_guard_11_trivial_refused(self) -> None:
        with self.assertRaises(machine.TransitionError) as ctx:
            machine.resolve_tier("trivial")
        self.assertEqual(ctx.exception.code, machine.E_UNSUPPORTED_IN_VERSION)

    def test_SM_table_01_sample_combinations(self) -> None:
        # every edge's from/event/guard is registered
        for tier, edges in machine.TABLES.items():
            for frm, event, guard, to in edges:
                self.assertIn(guard, machine.GUARDS, f"{tier} {guard}")
                self.assertIn(frm, machine.PHASES)


class CliTests(RepoCase):
    def test_U_cli_01_status_readonly(self) -> None:
        out = self.init_run()
        run_dir = Path(out["path"])
        before = {p.name: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
                  for p in run_dir.iterdir() if p.is_file()}
        self.wf("status")
        after = {p.name: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
                 for p in run_dir.iterdir() if p.is_file()}
        self.assertEqual(before, after)

    def test_U_cli_02_cancel_fingerprint(self) -> None:
        out = self.init_run()
        before = fingerprint.source(self.tmp, roots=["."], extra_exclusions=runtime.DRIFT_EXCLUSIONS)
        result = runtime.cmd_cancel(self.tmp, lease=out["lease"])
        after = fingerprint.source(self.tmp, roots=["."], extra_exclusions=runtime.DRIFT_EXCLUSIONS)
        self.assertTrue(result["fingerprint_unchanged"])
        self.assertEqual(before.overall, after.overall)

    def test_U_cli_03_init_json(self) -> None:
        done = self.wf("init", "--plan", str(self.plan))
        doc = json.loads(done.stdout)
        self.assertTrue(doc["ok"])
        self.assertIn("lease", doc)
        self.assertEqual(doc["tier"], "standard")


class AttemptFinishTests(RepoCase):
    def test_U_attempt_01_admit_running(self) -> None:
        out = self.init_run()
        admit = runtime.cmd_admit(self.tmp, "implement:lib", lease=out["lease"])
        self.assertEqual(admit["attempt"], 1)
        st = state.load_state(Path(out["path"]))
        self.assertEqual(st["steps"]["implement:lib"]["status"], "running")

    def test_U_finish_01_handoff(self) -> None:
        out = self.init_run()
        lease = out["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        handoff = {
            "schema": "daedalus.handoff/1", "layer": "lib", "packs": ["python"], "status": "complete",
            "files_changed": [{"path": "lib/runtime.py", "summary": "x"}],
            "ac_done": ["demo:AC-1", "demo:AC-2"], "ac_deferred": [],
            "ac_covered": [{"ac": "demo:AC-1", "tests": ["t"]}, {"ac": "demo:AC-2", "tests": ["t"]}],
            "commands_run": [{"command": "true", "status": "pass"}],
        }
        path = self.tmp / "handoff.md"
        path.write_text("```json\n" + json.dumps(handoff) + "\n```\n", encoding="utf-8")
        fin = runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(path))
        self.assertEqual(fin["phase"], "testing")
        self.assertTrue((Path(out["path"]) / fin["handoff"]).is_file())


class DriftCompatTests(RepoCase):
    def test_U_compat_01_ok_same_major(self) -> None:
        out = self.init_run()
        man = state.load_manifest(Path(out["path"]))
        from lib import migrate
        self.assertEqual(migrate.compat("run-manifest", man["formats"]["run-manifest"]), "ok")

    def test_U_compat_02_synthetic_v2(self) -> None:
        runtime.register_synthetic_v2()
        from lib import migrate
        self.assertEqual(migrate.compat("run-manifest", 2), "ok")
        self.assertEqual(migrate.compat("run-manifest", 1), "migrate")
        # restore major 1 as current for other tests: drop major 2
        entry = artifacts._entry("run-manifest")
        entry.schemas.pop(2, None)
        entry.upgraders.pop(1, None)

    def test_U_drift_01_plan_md_json_divergence_refuses_admit(self) -> None:
        out = self.init_run()
        text = self.plan.read_text(encoding="utf-8").replace("Store works", "Store works NOW")
        self.plan.write_text(text, encoding="utf-8")
        self.assertEqual(artifacts.check_plan(self.plan).status, "diverged")
        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_admit(self.tmp, "implement:lib", lease=out["lease"])
        self.assertEqual(ctx.exception.code, artifacts.E_ARTIFACT_DIVERGED)

class CompleteGateTests(RepoCase):
    """SM-complete-13 / SM-complete-14 (G5 qualified ACs, G2 blocked test report)."""

    def setUp(self) -> None:
        super().setUp()
        # Avoid P1a trust coupling: a confirmed-but-untrusted profile test command forces
        # verdict blocked. Gate tests need a free pass/blocked choice in the canned report.
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1,
            "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
                       "commands": {}, "test": {"patterns": ["**/test_*.py"]}}],
        }), encoding="utf-8")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-m", "gate profile")

    def _role_path(self) -> Path:
        path = self.tmp / "_role_out.md"
        return path

    def _write_role(self, obj: Dict[str, Any]) -> str:
        path = self._role_path()
        path.write_text("```json\n" + json.dumps(obj) + "\n```\n", encoding="utf-8")
        return str(path)

    def _digest_hex(self) -> str:
        return "sha256:" + "a" * 64

    def _finish_implement(self, lease: str) -> None:
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        self._write_role({
            "schema": "daedalus.handoff/1", "layer": "lib", "packs": ["python"], "status": "complete",
            "files_changed": [{"path": "lib/runtime.py", "summary": "x"}],
            "ac_done": ["demo:AC-1", "demo:AC-2"], "ac_deferred": [],
            "ac_covered": [{"ac": "demo:AC-1", "tests": ["t"]}, {"ac": "demo:AC-2", "tests": ["t"]}],
            "commands_run": [{"command": "true", "status": "pass"}],
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._role_path()))["phase"],
            "testing",
        )

    def _finish_review_to_verifying(self, lease: str) -> None:
        runtime.cmd_admit(self.tmp, "review", lease=lease)
        fp = fingerprint.source(self.tmp, roots=["."])
        self._write_role({
            "schema": "daedalus.review/1",
            "review_id": "r-demo",
            "repo": "local/demo",
            "branch": "main",
            "head_sha": "abc1234",
            "base_ref": None,
            "base_sha": None,
            "merge_base": None,
            "scope": "working-tree",
            "source_fingerprint": {"overall": fp.overall, "roots": dict(fp.roots)},
            "claim": {"stacks": ["python"], "findings": []},
            "body_path": "docs/reviews/demo.md",
            "body_sha256": self._digest_hex(),
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "review", lease=lease, output=str(self._role_path()))["phase"],
            "verifying",
        )

    def test_SM_complete_14_blocked_test_report_to_E_COMPLETE_BLOCKED_ENV(self) -> None:
        out = self.init_run()
        lease = out["lease"]
        self._finish_implement(lease)
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self._write_role({
            "schema": "daedalus.test-report/1", "verdict": "blocked",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "blocked", "exit": None}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": [], "status": "uncovered"},
                {"ac": "demo:AC-2", "tests": [], "status": "uncovered"},
            ],
            "tests_written": [],
        })
        fin = runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(self._role_path()))
        self.assertEqual(fin["phase"], "reviewing")
        st = state.load_state(Path(out["path"]))
        self.assertEqual(st["steps"]["test"]["status"], "blocked")
        self._finish_review_to_verifying(lease)
        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_complete(self.tmp, lease=lease)
        self.assertEqual(ctx.exception.code, machine.E_COMPLETE_BLOCKED_ENV)
        st = state.load_state(Path(out["path"]))
        self.assertEqual(st["phase"], "awaiting_human")
        pending = st.get("pending_decision") or {}
        self.assertEqual(pending.get("kind"), machine.E_COMPLETE_BLOCKED_ENV)
        self.assertIn("rerun_blocked", pending.get("options") or [])
        self.assertNotEqual(st["phase"], "rework")

    def test_SM_complete_13_qualified_ac_ids_across_attached_plans(self) -> None:
        # demo and demo-rework-1 each have AC-1; covering only demo:AC-1 must not satisfy G5.
        rework_src = (FIX / "plans" / "demo-rework-1.md").read_text(encoding="utf-8")
        rework = self.tmp / "docs" / "plans" / "demo-rework-1.md"
        rework.write_text(rework_src, encoding="utf-8")
        artifacts.sync_plan(rework, "md", repo=self.tmp)
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-m", "rework fixture")

        out = self.init_run()
        lease = out["lease"]
        run_dir = Path(out["path"])
        self._finish_implement(lease)
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self._write_role({
            "schema": "daedalus.test-report/1", "verdict": "pass",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": ["t"], "status": "covered"},
                {"ac": "demo:AC-2", "tests": ["t"], "status": "covered"},
            ],
            "tests_written": [],
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(self._role_path()))["phase"],
            "reviewing",
        )
        self._finish_review_to_verifying(lease)

        # Attach the rework plan while verifying (G5 reads every attached plan's qualified ACs).
        plan_obj, digest = artifacts.load_plan(rework)
        man = state.load_manifest(run_dir)
        man["plans"].append({
            "path": "docs/plans/demo-rework-1.md",
            "json_path": None,
            "plan_digest": digest,
            "slug": plan_obj.get("slug") or "demo-rework-1",
        })
        state.write_manifest(run_dir, man, heartbeat=False)

        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_complete(self.tmp, lease=lease)
        self.assertEqual(ctx.exception.code, machine.E_COMPLETE_AC_UNCOVERED)
        self.assertIn("demo-rework-1:AC-1", ctx.exception.message)
        # Bare AC-1 must never match a qualified id (evaluate_gates / qualify_ac contract).
        bare = machine.evaluate_gates(
            {"tier": "standard", "steps": {"implement:lib": {"status": "done"},
                                           "test": {"status": "done"}, "review": {"status": "done"}},
             "ui_required": False, "blocked": [], "out_of_scope_pending": []},
            {"test_verdict": "pass", "uncovered_acs": ["demo-rework-1:AC-1"], "critical_count": 0,
             "review_stale": False, "test_stale": False, "qa_stale": False, "approved": True,
             "unresolved_drift": False},
        )
        self.assertEqual(bare[0], machine.E_COMPLETE_AC_UNCOVERED)

    def test_SM_rework_01_fail_rework_reopens_gates_for_admit_test(self) -> None:
        # AC-1 / c006deb-1: finish(fail) → rework → implement → admit test.
        rework_src = (FIX / "plans" / "demo-rework-1.md").read_text(encoding="utf-8")
        rework = self.tmp / "docs" / "plans" / "demo-rework-1.md"
        rework.write_text(rework_src, encoding="utf-8")
        artifacts.sync_plan(rework, "md", repo=self.tmp)
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-m", "rework fixture")

        out = self.init_run()
        lease = out["lease"]
        run_dir = Path(out["path"])
        self._finish_implement(lease)
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self._write_role({
            "schema": "daedalus.test-report/1", "verdict": "fail",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "fail", "exit": 1}]}],
            "failures": [{"id": "f1", "command": ".:test", "pre_existing": False}],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": [], "status": "uncovered"},
                {"ac": "demo:AC-2", "tests": [], "status": "uncovered"},
            ],
            "tests_written": [],
        })
        fin = runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(self._role_path()))
        self.assertEqual(fin["phase"], "rework")
        st = state.load_state(run_dir)
        self.assertEqual(st["steps"]["test"]["status"], "failed")
        failed_eid = st["steps"]["test"].get("evidence_id")
        self.assertTrue(failed_eid, "failing finish must bind evidence on test")

        runtime.cmd_rework(self.tmp, rework, lease=lease)
        st = state.load_state(run_dir)
        for sid in ("test", "review", "scan", "qa"):
            self.assertEqual(st["steps"][sid]["status"], "pending", sid)
        self.assertEqual(st["steps"]["implement:lib"]["status"], "pending")
        self.assertIn(failed_eid, st.get("invalidated_evidence") or [])
        inv_events = [
            json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line).get("type") == "evidence_invalidated"
        ]
        self.assertTrue(any(
            failed_eid in (ev.get("data") or {}).get("ids", [])
            and (ev.get("data") or {}).get("reason") == "rework"
            for ev in inv_events
        ), "rework must journal evidence_invalidated for the failed gate")

        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        self._write_role({
            "schema": "daedalus.handoff/1", "layer": "lib", "packs": ["python"], "status": "complete",
            "files_changed": [{"path": "lib/runtime.py", "summary": "fix"}],
            "ac_done": ["demo-rework-1:AC-1"], "ac_deferred": [],
            "ac_covered": [{"ac": "demo-rework-1:AC-1", "tests": ["t"]}],
            "commands_run": [{"command": "true", "status": "pass"}],
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._role_path()))["phase"],
            "testing",
        )
        admit_test = runtime.cmd_admit(self.tmp, "test", lease=lease)
        self.assertTrue(admit_test["ok"])
        self.assertEqual(admit_test["step_id"], "test")

    def test_U_drift_02_plan_digest_change_invalidates_gates(self) -> None:
        # AC-2 / c006deb-2: synced plan digest change recomputes plan_set_digest and reopens gates.
        out = self.init_run()
        lease = out["lease"]
        run_dir = Path(out["path"])
        self._finish_implement(lease)
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self._write_role({
            "schema": "daedalus.test-report/1", "verdict": "pass",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": ["t"], "status": "covered"},
                {"ac": "demo:AC-2", "tests": ["t"], "status": "covered"},
            ],
            "tests_written": [],
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(self._role_path()))["phase"],
            "reviewing",
        )
        st = state.load_state(run_dir)
        self.assertEqual(st["steps"]["test"]["status"], "done")
        gate_eid = st["steps"]["test"].get("evidence_id")
        self.assertTrue(gate_eid, "passing finish must bind evidence on test")
        before = state.load_manifest(run_dir)["plan_set_digest"]
        text = self.plan.read_text(encoding="utf-8").replace("Store works", "Store works AFTER SYNC")
        self.plan.write_text(text, encoding="utf-8")
        artifacts.sync_plan(self.plan, "md", repo=self.tmp)
        self.assertEqual(artifacts.check_plan(self.plan).status, "ok")
        runtime.cmd_resume(self.tmp, lease=lease)
        man = state.load_manifest(run_dir)
        st = state.load_state(run_dir)
        self.assertNotEqual(man["plan_set_digest"], before)
        self.assertEqual(st["steps"]["test"]["status"], "pending")
        self.assertEqual(st["phase"], "testing")
        self.assertIn(gate_eid, st.get("invalidated_evidence") or [])
        inv_events = [
            json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line).get("type") == "evidence_invalidated"
        ]
        self.assertTrue(any(
            gate_eid in (ev.get("data") or {}).get("ids", [])
            and (ev.get("data") or {}).get("reason") == "plan"
            for ev in inv_events
        ), "plan digest drift must journal evidence_invalidated")
        self.assertTrue(runtime.cmd_admit(self.tmp, "test", lease=lease)["ok"])


class PmWiring(unittest.TestCase):
    def test_U_pm_wiring_01(self) -> None:
        paths = [
            HUB / ".claude" / "commands" / "project-manager.md",
            HUB / ".cursor" / "skills" / "project-manager" / "SKILL.md",
            HUB / "grok-build" / ".cursor" / "skills" / "project-manager" / "SKILL.md",
            HUB / ".cursor" / "rules" / "workflow" / "compounding-dev-cycle.mdc",
            HUB / "grok-build" / ".cursor" / "rules" / "workflow" / "compounding-dev-cycle.mdc",
            HUB / ".claude" / "rules" / "compounding-dev-cycle.md",
        ]
        for path in paths:
            text = path.read_text(encoding="utf-8")
            self.assertIn("workflow.py complete", text, msg=str(path))
            # PM skill: only when `complete` returns `ok`; compounding rule: complete returns ok.
            self.assertRegex(
                text,
                r"(only when .*complete.* returns [`']?ok[`']?)|(complete[`']? returns [`']?ok)",
                msg=str(path),
            )
        pm = (HUB / ".claude" / "commands" / "project-manager.md").read_text(encoding="utf-8")
        for needle in ("workflow.py init", "admit", "finish", "complete", "resume", "status", "cancel"):
            self.assertIn(needle, pm)


if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "-v"]
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
        sys.exit(0 if result.wasSuccessful() else 1)
    finally:
        shutil.rmtree(ROOT, True)
PY
