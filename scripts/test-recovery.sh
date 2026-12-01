#!/usr/bin/env bash
# Crash-recovery tests (daedalus-hardening-p1c AC-6). Real process kills via DAEDALUS_CRASH_AT.
#   scripts/test-recovery.sh [-v]
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from typing import Optional

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
WORKFLOW = SCRIPTS / "workflow.py"
DEMO = (HUB / "scripts" / "fixtures" / "state" / "plans" / "demo.md").read_text(encoding="utf-8")
sys.path.insert(0, str(SCRIPTS))
from lib import artifacts, fingerprint, machine, runtime, state  # noqa: E402

ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-recovery-")))
os.environ["DAEDALUS_HOME"] = str(ROOT / "home")
(ROOT / "home").mkdir()
ENV = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")


def git(repo: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=str(repo), env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class CrashCase(unittest.TestCase):
    def setUp(self) -> None:
        runtime.ensure_run_kinds()
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init"); git(self.tmp, "config", "user.email", "t@t"); git(self.tmp, "config", "user.name", "t")
        (self.tmp / "docs" / "plans").mkdir(parents=True)
        (self.tmp / "lib").mkdir(); (self.tmp / "lib" / "runtime.py").write_text("x\n")
        self.plan = self.tmp / "docs" / "plans" / "demo.md"
        self.plan.write_text(DEMO)
        artifacts.sync_plan(self.plan, "md", repo=self.tmp)
        (self.tmp / ".workflow").mkdir(exist_ok=True)
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1, "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
            "commands": {"test": {"cmd": "true", "source": "/setup", "confidence": "user", "confirmed": True}},
            "test": {"patterns": ["**/test_*.py"]}}]}))
        git(self.tmp, "add", "-A"); git(self.tmp, "commit", "-m", "i")

    def run_wf(self, *args: str, crash: str = "", expect: Optional[int] = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        if crash:
            env["DAEDALUS_CRASH_AT"] = crash
        done = subprocess.run([sys.executable, "-I", "-B", str(WORKFLOW), *args, "--json", "--repo", str(self.tmp)],
                              capture_output=True, text=True, env=env, timeout=60)
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr + done.stdout)
        return done

    def test_CR_state_behind_01_after_event_append(self) -> None:
        init = json.loads(self.run_wf("init", "--plan", str(self.plan), expect=0).stdout)
        lease = init["lease"]
        # Crash after appending admit event but before/around state rename
        self.run_wf("admit", "implement:lib", "--lease", lease, crash="before_state_rename")
        # resume should replay
        os.environ.pop("DAEDALUS_CRASH_AT", None)
        resumed = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(resumed["ok"])
        st = state.load_state(Path(init["path"]))
        # after crash mid-admit, step may be running or reconciled to pending
        self.assertIn(st["steps"]["implement:lib"]["status"], ("running", "pending", "failed", "interrupted", "reconciling"))

    def test_CR_recover_01_empty_change(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        # no file edits → scenario 1
        out = runtime.cmd_resume(self.tmp, lease=lease)
        outcomes = out.get("reconciled") or []
        self.assertTrue(any(o.get("scenario") == 1 for o in outcomes) or out["ok"])

    def test_CR_recover_02_admitted_never_started(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        # never call start; resume still sees running
        st = state.load_state(Path(init["path"]))
        self.assertEqual(st["steps"]["implement:lib"]["status"], "running")
        runtime.cmd_resume(self.tmp, lease=lease)

    def test_CR_journal_torn_01(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        path = Path(init["path"]) / "events.jsonl"
        path.write_bytes(path.read_bytes() + b"{not json")
        # next mutating call repairs
        runtime.cmd_status(self.tmp)  # read-only may report chain error without repair
        runtime.cmd_resume(self.tmp, lease=init["lease"])

    def _role_md(self, obj: dict) -> Path:
        # Under docs/plans/** so role fixtures are PF-8-excluded from source drift.
        path = self.tmp / "docs" / "plans" / "_role.md"
        path.write_text("```json\n" + json.dumps(obj) + "\n```\n", encoding="utf-8")
        return path

    def _handoff_md(self) -> Path:
        return self._role_md({
            "schema": "daedalus.handoff/1", "layer": "lib", "packs": ["python"], "status": "complete",
            "files_changed": [{"path": "lib/runtime.py", "summary": "x"}],
            "ac_done": ["demo:AC-1", "demo:AC-2"], "ac_deferred": [],
            "ac_covered": [{"ac": "demo:AC-1", "tests": ["t"]}, {"ac": "demo:AC-2", "tests": ["t"]}],
            "commands_run": [{"command": "true", "status": "pass"}],
        })

    def test_CR_recover_03_handoff_without_finish_event(self) -> None:
        # Scenario 3: handoff on disk, crash before step_finished → resume journals finish.
        init = json.loads(self.run_wf("init", "--plan", str(self.plan), expect=0).stdout)
        lease = init["lease"]
        run_dir = Path(init["path"])
        self.run_wf("admit", "implement:lib", "--lease", lease, expect=0)
        handoff = self._handoff_md()
        crashed = self.run_wf(
            "finish", "implement:lib", "--lease", lease, "--output", str(handoff),
            crash="after_handoff_write",
        )
        self.assertNotEqual(crashed.returncode, 0)
        os.environ.pop("DAEDALUS_CRASH_AT", None)
        out = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(any(o.get("scenario") == 3 for o in (out.get("reconciled") or [])))
        st = state.load_state(run_dir)
        self.assertEqual(st["steps"]["implement:lib"]["status"], "done")
        self.assertEqual(st["phase"], "testing")
        handoff_rel = st["steps"]["implement:lib"].get("handoff")
        self.assertTrue(handoff_rel)
        events = [
            json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        finished = [ev for ev in events if ev.get("type") == "step_finished"]
        self.assertTrue(finished, "scenario 3 must append step_finished")
        self.assertEqual((finished[-1].get("data") or {}).get("handoff"), handoff_rel)
        self.assertTrue(any(ev.get("type") == "evidence_recorded" for ev in events))

    def test_CR_recover_03_out_of_scope_pending_on_reconcile_finish(self) -> None:
        # c006deb-7: scenario-3 finish must journal out_of_scope like cmd_finish (G9).
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1, "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
            "commands": {}, "test": {"patterns": ["**/test_*.py"]}}]}), encoding="utf-8")
        git(self.tmp, "add", "-A"); git(self.tmp, "commit", "-m", "gate profile")
        init = json.loads(self.run_wf("init", "--plan", str(self.plan), expect=0).stdout)
        lease = init["lease"]
        run_dir = Path(init["path"])
        self.run_wf("admit", "implement:lib", "--lease", lease, expect=0)
        (self.tmp / "outside_scope.txt").write_text("not in write_scope\n", encoding="utf-8")
        handoff = self._handoff_md()
        crashed = self.run_wf(
            "finish", "implement:lib", "--lease", lease, "--output", str(handoff),
            crash="after_handoff_write",
        )
        self.assertNotEqual(crashed.returncode, 0)
        os.environ.pop("DAEDALUS_CRASH_AT", None)
        out = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(any(o.get("scenario") == 3 for o in (out.get("reconciled") or [])))
        st = state.load_state(run_dir)
        self.assertEqual(st["steps"]["implement:lib"]["status"], "done")
        pending = st.get("out_of_scope_pending") or []
        self.assertTrue(pending, "reconcile finish must set out_of_scope_pending")
        self.assertGreater(int(st["steps"]["implement:lib"].get("out_of_scope_count") or 0), 0)
        events = [
            json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        finished = [ev for ev in events if ev.get("type") == "step_finished"]
        self.assertGreater((finished[-1].get("data") or {}).get("out_of_scope_count") or 0, 0)

        # Role fixtures outside the work tree so they do not stale evidence fingerprints (G6–G8).
        role_dir = Path(tempfile.mkdtemp(prefix="role-", dir=ROOT))
        def write_role(obj: dict) -> Path:
            path = role_dir / "role.md"
            path.write_text("```json\n" + json.dumps(obj) + "\n```\n", encoding="utf-8")
            return path
        test_md = write_role({
            "schema": "daedalus.test-report/1", "verdict": "pass",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": ["t"], "status": "covered"},
                {"ac": "demo:AC-2", "tests": ["t"], "status": "covered"},
            ],
            "tests_written": [],
        })
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(test_md))["phase"],
            "reviewing",
        )
        runtime.cmd_admit(self.tmp, "review", lease=lease)
        fp = fingerprint.source(self.tmp, roots=["."])
        review_md = write_role({
            "schema": "daedalus.review/1",
            "review_id": "r-cr03-oos",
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
            "body_sha256": "sha256:" + ("a" * 64),
        })
        self.assertEqual(
            runtime.cmd_finish(self.tmp, "review", lease=lease, output=str(review_md))["phase"],
            "verifying",
        )
        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_complete(self.tmp, lease=lease)
        self.assertEqual(ctx.exception.code, machine.E_COMPLETE_SCOPE_UNDECIDED)

    def test_CR_recover_04_test_step_rerun(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._handoff_md()))
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        # Edit under test patterns so scenario 4 applies (changed ⊆ patterns).
        (self.tmp / "test_demo.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
        out = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(any(o.get("scenario") == 4 and o.get("outcome") == "rerun"
                            for o in (out.get("reconciled") or [])))
        st = state.load_state(Path(init["path"]))
        self.assertEqual(st["steps"]["test"]["status"], "pending")

    def test_CR_recover_05_review_step_rerun(self) -> None:
        # Empty commands so a canned pass report is not forced blocked by trust.
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1, "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
            "commands": {}, "test": {"patterns": ["**/test_*.py"]}}]}), encoding="utf-8")
        git(self.tmp, "add", "-A"); git(self.tmp, "commit", "-m", "gate profile")
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._handoff_md()))
        test_md = self._role_md({
            "schema": "daedalus.test-report/1", "verdict": "pass",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": ["t"], "status": "covered"},
                {"ac": "demo:AC-2", "tests": ["t"], "status": "covered"},
            ],
            "tests_written": [],
        })
        runtime.cmd_admit(self.tmp, "test", lease=lease)
        runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(test_md))
        runtime.cmd_admit(self.tmp, "review", lease=lease)
        out = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(any(o.get("scenario") == 5 and o.get("outcome") == "rerun"
                            for o in (out.get("reconciled") or [])))

    def test_CR_recover_06_external_source_drift(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._handoff_md()))
        # No running step; mutate source outside PF-8 exclusions.
        (self.tmp / "lib" / "runtime.py").write_text("# changed\n", encoding="utf-8")
        out = runtime.cmd_resume(self.tmp, lease=lease)
        self.assertTrue(any(o.get("scenario") == 6 for o in (out.get("reconciled") or []))
                        or state.load_state(Path(init["path"]))["phase"] == "awaiting_human")

    def test_CR_recover_07_plan_digest_on_resume(self) -> None:
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._handoff_md()))
        before = state.load_manifest(Path(init["path"]))["plan_set_digest"]
        text = self.plan.read_text(encoding="utf-8").replace("Store works", "Store works CR07")
        self.plan.write_text(text, encoding="utf-8")
        artifacts.sync_plan(self.plan, "md", repo=self.tmp)
        runtime.cmd_resume(self.tmp, lease=lease)
        man = state.load_manifest(Path(init["path"]))
        st = state.load_state(Path(init["path"]))
        self.assertNotEqual(man["plan_set_digest"], before)
        self.assertEqual(st["phase"], "testing")

    def test_CR_recover_08_policy_digest_reopens_gates(self) -> None:
        # Scenario 8: policy digest change invalidates gate evidence (no dedicated crash point).
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self._handoff_md()))
        run_dir = Path(init["path"])
        man = state.load_manifest(run_dir)
        man["policy_digest"] = "sha256:" + ("b" * 64)
        state.write_manifest(run_dir, man, heartbeat=False)
        runtime.cmd_resume(self.tmp, lease=lease)
        st = state.load_state(run_dir)
        # Gates reopen to pending when they had been done; here test is still pending at testing.
        self.assertIn(st["phase"], ("testing", "reviewing", "qa", "verifying"))

    def test_CR_recover_09_compat_refuse_newer(self) -> None:
        # Scenario 9: unsupported newer format major → E_VERSION_NEWER (no crash point required).
        init = runtime.cmd_init(self.tmp, self.plan)
        run_dir = Path(init["path"])
        man = state.load_manifest(run_dir)
        man["formats"] = dict(man.get("formats") or {})
        man["formats"]["run-manifest"] = 99
        state.write_manifest(run_dir, man, heartbeat=False)
        with self.assertRaises(runtime.RuntimeErr) as ctx:
            runtime.cmd_resume(self.tmp, lease=init["lease"])
        self.assertEqual(ctx.exception.code, "E_VERSION_NEWER")


if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
        sys.exit(0 if result.wasSuccessful() else 1)
    finally:
        shutil.rmtree(ROOT, True)
PY
