#!/usr/bin/env bash
# Tests for the migration framework (plan daedalus-hardening-p1b, chunk 3: AC-13, T12). Python unittest, standard
# library only; no network, no model, no git needed (a `.git` folder marks a temporary repository).
#
#   scripts/test-migrate.sh          run every test; exit 1 on any failure
#   scripts/test-migrate.sh -v       verbose unittest output
#
# Test ids (grep for them): U-migrate-01 (compat: ok / migrate / refuse), U-migrate-02 (register shares the
# artifact registry; the N-1 reader upgrades in memory and leaves the file alone), U-migrate-03 (a /1 -> /2
# migration with a backup), U-migrate-04 (--dry-run writes nothing), U-migrate-05 (newer and older versions are
# refused with recovery steps, nothing written), U-migrate-06 (a failing backup or upgrader leaves the file as it
# was), U-migrate-07 (the 0.4.0 plan adopter, "plan/0" -> plan/1), U-migrate-08 (the `artifacts.py migrate` CLI,
# shipped kinds, user-folder backups).
#
# The synthetic kind "synthetic" (scripts/fixtures/migrate/synthetic.N.schema.json) is registered by the tests only;
# it is never shipped. Every test works in temporary folders.
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations  # Python 3.8+

import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from typing import Any, Dict, Optional

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
ARTIFACTS_CLI = SCRIPTS / "artifacts.py"
FIXTURES = HUB / "scripts" / "fixtures"
SYNTHETIC = FIXTURES / "migrate"
sys.path.insert(0, str(SCRIPTS))
for name in ("CLAUDE_PROJECT_DIR", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
    os.environ.pop(name, None)
ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-migrate-tests-")))
os.environ.update({"HOME": str(ROOT / "home"), "DAEDALUS_HOME": str(ROOT / "daedalus-home")})
from lib import artifacts, migrate  # noqa: E402
from lib.artifacts import ArtifactError  # noqa: E402

V1 = {"schema": "daedalus.synthetic/1", "name": "box", "size": 12}


def upgrade_1_to_2(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {"schema": "daedalus.synthetic/2", "name": doc["name"], "dimensions": {"width": doc["size"], "height": doc["size"]}}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.addCleanup(artifacts._REGISTRY.pop, "synthetic", None)
        (self.tmp / ".git").mkdir()                                                   # marks the repository root

    def register(self, majors: int = 2, upgraders: bool = True) -> None:
        artifacts._REGISTRY.pop("synthetic", None)
        for major in range(1, majors + 1):
            artifacts.register_kind("synthetic", major, SYNTHETIC / f"synthetic.{major}.schema.json")
        if upgraders:
            migrate.register("synthetic", 1, upgrade_1_to_2)

    def put(self, rel: str, doc: Any) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        return path

    def cli(self, *args: str, expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, "-I", "-B", str(ARTIFACTS_CLI), *args], capture_output=True, text=True,
                              cwd=str(self.tmp), env=dict(os.environ), timeout=120)
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr + done.stdout)
        return done

    def backups(self, root: Optional[Path] = None) -> list:
        folder = (root or self.tmp) / ".workflow" / "backups"
        return sorted(folder.iterdir()) if folder.is_dir() else []


class Migrate(Case):
    def test_U_migrate_01_compat(self) -> None:
        self.register()
        self.assertEqual(migrate.compat("synthetic", 2), "ok")
        self.assertEqual(migrate.compat("synthetic", 1), "migrate")
        self.assertEqual(migrate.compat("synthetic", 3), "refuse")
        self.assertEqual(migrate.compat("synthetic", 0), "refuse")
        self.assertEqual(migrate.compat("no-such-kind", 1), "refuse")
        self.assertEqual(migrate.compat("synthetic", True), "refuse")                  # a boolean isn't a major
        self.assertEqual(migrate.compat("synthetic", "1"), "refuse")                    # type: ignore[arg-type]
        self.assertEqual(migrate.compat("handoff", 1), "ok")                            # shipped kinds, current major 1
        self.assertEqual(migrate.compat("handoff", 2), "refuse")
        self.assertEqual(migrate.compat("handoff", 0), "refuse")
        self.assertEqual(migrate.compat("plan", 0), "migrate")                          # the 0.4.0 plan adopter
        self.assertEqual(migrate.compat("plan", 1), "ok")
        self.register(majors=3)                                                          # N=3: /2 migrates, /1 is too old
        migrate.register("synthetic", 2, lambda doc: dict(doc, schema="daedalus.synthetic/3"))
        self.assertEqual([migrate.compat("synthetic", m) for m in (1, 2, 3, 4)], ["refuse", "migrate", "ok", "refuse"])
        self.register(majors=2, upgraders=False)                                         # N-1 without an upgrader can't migrate
        self.assertEqual(migrate.compat("synthetic", 1), "refuse")

    def test_U_migrate_02_register_shares_the_registry_and_the_n_minus_1_reader_works(self) -> None:
        self.register(upgraders=False)
        migrate.register("synthetic", 1, upgrade_1_to_2)
        self.assertIs(artifacts._entry("synthetic").upgraders[1], upgrade_1_to_2)
        path = self.put("old.json", V1)
        before = path.read_bytes()
        loaded = artifacts.load(path)                                                    # N-1: validated, then upgraded in memory
        self.assertEqual(loaded, {"schema": "daedalus.synthetic/2", "name": "box", "dimensions": {"width": 12, "height": 12}})
        self.assertEqual(path.read_bytes(), before, "the reader never rewrites the file")
        self.assertEqual(self.backups(), [])
        self.register(upgraders=False)
        with self.assertRaises(ArtifactError) as caught:                                 # no upgrader registered
            artifacts.load(path)
        self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")
        # P1a and P1c register their formats through the same table
        migrate.register("trust", 0, lambda doc: doc)
        self.assertIn(0, artifacts._entry("trust").upgraders)
        artifacts._entry("trust").upgraders.pop(0)

    def test_U_migrate_03_a_file_moves_from_n_minus_1_to_n_with_a_backup(self) -> None:
        self.register()
        path = self.put("state/box.json", V1)
        original = path.read_bytes()
        report = migrate.migrate_file(path)
        self.assertEqual((report["status"], report["migrated"], report["dry_run"], report["kind"], report["from"], report["to"]),
                         ("migrated", True, False, "synthetic", 1, 2))
        now = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(now["schema"], "daedalus.synthetic/2")
        self.assertEqual(artifacts.load(path), now)                                      # reads back as the current version
        self.assertEqual(report["digest_after"], artifacts.digest(now))
        self.assertEqual(report["digest_before"], artifacts.digest(V1))
        folder = Path(report["backup"])
        self.assertEqual((folder / "state" / "box.json").read_bytes(), original)         # repo-relative path under the stamp
        self.assertEqual(folder.parent, self.tmp / ".workflow" / "backups")
        self.assertRegex(folder.name, r"^[0-9]{8}T[0-9]{6}Z(-[0-9]+)?$")
        ignore = (self.tmp / ".workflow" / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(ignore.count("backups/"), 1)
        again = migrate.migrate_file(path)                                               # already current: nothing to do
        self.assertEqual((again["status"], again["migrated"], again["backup"]), ("current", False, None))
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), now)

    def test_U_migrate_04_dry_run_writes_nothing(self) -> None:
        self.register()
        path = self.put("box.json", V1)
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        report = migrate.migrate_file(path, dry_run=True)
        self.assertEqual((report["status"], report["migrated"], report["dry_run"], report["backup"]),
                         ("would-migrate", False, True, None))
        self.assertEqual(report["digest_after"], artifacts.digest(upgrade_1_to_2(V1)))
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertFalse((self.tmp / ".workflow").exists(), "a dry run makes no backup folder and no .gitignore")

    def test_U_migrate_05_newer_and_older_versions_are_refused_with_recovery_steps(self) -> None:
        self.register()
        newer = self.put("newer.json", {"schema": "daedalus.synthetic/3", "name": "x"})
        with self.assertRaises(ArtifactError) as caught:
            migrate.migrate_file(newer)
        self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")
        self.assertIn("newer Daedalus", caught.exception.message)
        self.assertIn("/3", caught.exception.message)
        self.assertIn("/1", caught.exception.message)                                    # the range it does migrate
        self.assertIn("upgrade Daedalus", caught.exception.fix)
        self.assertIn("finish", caught.exception.fix)
        self.register(majors=3)
        migrate.register("synthetic", 2, lambda doc: dict(doc, schema="daedalus.synthetic/3"))
        old = self.put("old.json", V1)
        before = old.read_bytes()
        with self.assertRaises(ArtifactError) as caught:
            migrate.migrate_file(old)
        self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")
        self.assertIn("older than the supported range", caught.exception.message)
        self.assertIn("restart", caught.exception.fix)
        self.assertIn("one major at a time", caught.exception.fix)
        self.assertEqual(old.read_bytes(), before)
        invalid = self.put("invalid.json", {"schema": "daedalus.synthetic/2", "name": ""})  # invalid under its own schema
        self.register()
        with self.assertRaises(ArtifactError) as bad:
            migrate.migrate_file(invalid)
        self.assertEqual(bad.exception.code, "E_ARTIFACT_INVALID")
        not_a_kind = self.put("odd.json", {"schema": "daedalus.unheard-of/1"})
        with self.assertRaises(ArtifactError) as unknown:
            migrate.migrate_file(not_a_kind)
        self.assertEqual(unknown.exception.code, "E_ARTIFACT_KIND")
        for bad_input in ({"name": "no schema"}, [1, 2]):
            with self.assertRaises(ArtifactError):
                migrate.migrate_file(self.put("bad.json", bad_input))
        with self.assertRaises(ArtifactError) as missing:
            migrate.migrate_file(self.tmp / "missing.json")
        self.assertEqual(missing.exception.code, "E_ARTIFACT_READ")
        self.assertEqual(self.backups(), [], "refusals write nothing")

    def test_U_migrate_06_a_failing_backup_or_upgrader_leaves_the_file_as_it_was(self) -> None:
        self.register()
        path = self.put("box.json", V1)
        before = path.read_bytes()
        (self.tmp / ".workflow").mkdir()
        (self.tmp / ".workflow" / "backups").write_text("a file where the backup folder should be", encoding="utf-8")
        with self.assertRaises(ArtifactError) as caught:
            migrate.migrate_file(path)
        self.assertEqual(caught.exception.code, "E_MIGRATE_BACKUP")
        self.assertEqual(path.read_bytes(), before, "no backup, no overwrite")
        (self.tmp / ".workflow" / "backups").unlink()
        migrate.register("synthetic", 1, lambda doc: {"schema": "daedalus.synthetic/2", "name": ""})   # an invalid result
        with self.assertRaises(ArtifactError) as bad:
            migrate.migrate_file(path)
        self.assertEqual(bad.exception.code, "E_ARTIFACT_UPGRADE")
        migrate.register("synthetic", 1, lambda doc: "not an object")                     # type: ignore[arg-type,return-value]
        with self.assertRaises(ArtifactError) as odd:
            migrate.migrate_file(path)
        self.assertEqual(odd.exception.code, "E_ARTIFACT_UPGRADE")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_U_migrate_07_the_plan_adopter_is_registered(self) -> None:
        plan = self.tmp / "docs" / "plans" / "legacy.md"
        plan.parent.mkdir(parents=True)
        original = (FIXTURES / "artifacts" / "plans" / "legacy-table.md").read_text(encoding="utf-8")
        plan.write_text(original, encoding="utf-8")
        dry = migrate.migrate_file(plan, dry_run=True)
        self.assertEqual((dry["status"], dry["kind"], dry["from"], dry["to"], dry["migrated"], dry["backup"]),
                         ("would-migrate", "plan", 0, 1, False, None))
        self.assertGreater(dry["ac"], 0)
        self.assertEqual(plan.read_text(encoding="utf-8"), original)
        self.assertFalse(plan.with_suffix(".json").exists())
        done = migrate.migrate_file(plan)
        self.assertEqual((done["status"], done["migrated"]), ("migrated", True))
        self.assertTrue(plan.with_suffix(".json").is_file())
        self.assertEqual(artifacts.check_plan(plan).status, "ok")
        self.assertEqual((Path(done["backup"]) / "docs" / "plans" / "legacy.md").read_text(encoding="utf-8"), original)
        self.assertEqual(artifacts.load(plan.with_suffix(".json"), "plan")["schema"], "daedalus.plan/1")
        again = migrate.migrate_file(plan)                                                # fenced already: nothing to do
        self.assertEqual((again["status"], again["migrated"]), ("current", False))
        ambiguous = self.tmp / "docs" / "plans" / "ambiguous.md"
        ambiguous.write_text((FIXTURES / "artifacts" / "plans" / "legacy-ambiguous.md").read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaises(ArtifactError) as caught:
            migrate.migrate_file(ambiguous)
        self.assertEqual(caught.exception.code, "E_ADOPT_AMBIGUOUS")
        self.assertFalse(ambiguous.with_suffix(".json").exists())

    def test_U_migrate_08_cli(self) -> None:
        handoff = json.loads((FIXTURES / "artifacts" / "reports" / "handoff.json").read_text(encoding="utf-8"))
        path = self.put("reports/h.json", handoff)
        ok = json.loads(self.cli("migrate", str(path)).stdout)
        self.assertEqual((ok["status"], ok["kind"], ok["migrated"]), ("current", "handoff", False))
        dry = json.loads(self.cli("migrate", str(path), "--dry-run").stdout)
        self.assertTrue(dry["dry_run"])
        newer = self.put("reports/newer.json", dict(handoff, schema="daedalus.handoff/2"))
        refused = self.cli("migrate", str(newer), expect=3)
        self.assertEqual(json.loads(refused.stdout)["error"]["code"], "E_SCHEMA_VERSION")
        self.assertIn("upgrade Daedalus", refused.stderr)
        self.cli("migrate", str(self.tmp / "missing.json"), expect=4)
        self.cli("migrate", expect=2)
        self.assertEqual(self.backups(), [])
        legacy = self.tmp / "docs" / "plans" / "p.md"                                     # a plan through the CLI, user-folder backup
        legacy.parent.mkdir(parents=True)
        legacy.write_text((FIXTURES / "artifacts" / "plans" / "legacy-bullets.md").read_text(encoding="utf-8"), encoding="utf-8")
        user = self.tmp / "user-folder"
        user.mkdir()
        done = json.loads(self.cli("migrate", str(legacy), "--repo", str(user)).stdout)
        self.assertEqual((done["status"], done["migrated"]), ("migrated", True))
        self.assertTrue(Path(done["backup"]).is_relative_to(user) if hasattr(Path, "is_relative_to")
                        else str(done["backup"]).startswith(str(user)))
        self.assertEqual(self.backups(), [])
        self.assertEqual(len(self.backups(user)), 1)


if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv[1:] else 1
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=verbosity, exit=False).result
    finally:
        shutil.rmtree(str(ROOT), ignore_errors=True)
    sys.exit(0 if result.wasSuccessful() else 1)
PY
