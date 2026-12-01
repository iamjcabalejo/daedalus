#!/usr/bin/env bash
# Fake run init → ready with canned role outputs (daedalus-hardening-p1c AC-14 / §5).
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
DEMO = (HUB / "scripts" / "fixtures" / "state" / "plans" / "demo.md").read_text(encoding="utf-8")
sys.path.insert(0, str(SCRIPTS))
from lib import artifacts, runtime, state, fingerprint, wfconfig  # noqa: E402
from lib.version import DAEDALUS_VERSION  # noqa: E402

ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-e2e-")))
os.environ["DAEDALUS_HOME"] = str(ROOT / "home")
(ROOT / "home").mkdir()
ENV = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")


def git(repo: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=str(repo), env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def digest_hex() -> str:
    return "sha256:" + "a" * 64


class E2E(unittest.TestCase):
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
        # No committed test commands: avoids trust-store coupling; the canned report covers ACs directly.
        (self.tmp / ".workflow" / "profile.json").write_text(json.dumps({
            "schema": 1, "roots": [{"path": ".", "layer": "lib", "packs": ["python"], "ui": {"present": False},
            "commands": {}, "test": {"patterns": ["**/test_*.py"]}}]}))
        git(self.tmp, "add", "-A"); git(self.tmp, "commit", "-m", "i")
        # Outside the work tree so canned outputs don't change the source fingerprint between steps.
        self.out = Path(tempfile.mkdtemp(prefix="role-", dir=ROOT)) / "role.md"

    def write_role(self, obj: dict) -> str:
        self.out.write_text("```json\n" + json.dumps(obj) + "\n```\n", encoding="utf-8")
        return str(self.out)

    def test_e2e_init_to_ready(self) -> None:
        self.assertEqual(DAEDALUS_VERSION, "0.5.0")
        init = runtime.cmd_init(self.tmp, self.plan)
        lease = init["lease"]
        runtime.cmd_admit(self.tmp, "implement:lib", lease=lease)
        self.write_role({
            "schema": "daedalus.handoff/1", "layer": "lib", "packs": ["python"], "status": "complete",
            "files_changed": [{"path": "lib/runtime.py", "summary": "x"}],
            "ac_done": ["demo:AC-1", "demo:AC-2"], "ac_deferred": [],
            "ac_covered": [{"ac": "demo:AC-1", "tests": ["t"]}, {"ac": "demo:AC-2", "tests": ["t"]}],
            "commands_run": [{"command": "true", "status": "pass"}],
        })
        self.assertEqual(runtime.cmd_finish(self.tmp, "implement:lib", lease=lease, output=str(self.out))["phase"], "testing")

        runtime.cmd_admit(self.tmp, "test", lease=lease)
        self.write_role({
            "schema": "daedalus.test-report/1", "verdict": "pass",
            "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
            "failures": [],
            "ac_coverage": [
                {"ac": "demo:AC-1", "tests": ["t"], "status": "covered"},
                {"ac": "demo:AC-2", "tests": ["t"], "status": "covered"},
            ],
            "tests_written": [],
        })
        self.assertEqual(runtime.cmd_finish(self.tmp, "test", lease=lease, output=str(self.out))["phase"], "reviewing")

        runtime.cmd_admit(self.tmp, "review", lease=lease)
        fp = fingerprint.source(self.tmp, roots=["."])
        self.write_role({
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
            "body_sha256": digest_hex(),
        })
        # body file for write_report path — extract only needs JSON block
        phase = runtime.cmd_finish(self.tmp, "review", lease=lease, output=str(self.out))["phase"]
        self.assertEqual(phase, "verifying")

        done = runtime.cmd_complete(self.tmp, lease=lease)
        self.assertEqual(done["phase"], "ready")
        st = runtime.cmd_status(self.tmp)
        self.assertEqual(st["phase"], "ready")
        self.assertTrue(st["completion"]["eligible"])

    def test_cross_plan_canonical(self) -> None:
        # P1a resolve validates; shared canonical serializer
        resolved = wfconfig.resolve(self.tmp)
        doc = resolved.to_json()
        self.assertEqual(doc["schema"], "daedalus.policy/1")
        sample = {"a": 1, "b": [2, 3]}
        self.assertEqual(artifacts.canonical_bytes(sample), artifacts.canonical_bytes(sample))


if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
        sys.exit(0 if result.wasSuccessful() else 1)
    finally:
        shutil.rmtree(ROOT, True)
PY
