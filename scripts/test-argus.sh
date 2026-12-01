#!/usr/bin/env bash
# Tests for argus-prepare.py and argus-usage.py (plan argus-token-diet: AC-1..5, AC-13, AC-14).
# Python unittest, standard library only; no network, no model.
#
#   scripts/test-argus.sh       run every case; exit 1 on any failure
#   scripts/test-argus.sh -v    verbose
#
# Cases: prepare-01..12, prepare-08b, skill-01, refs-01..02, role-01..03, usage-01..03
# (see docs/plans/argus-token-diet.md §5 and argus-token-diet-rework-2.md).
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
PREPARE = HUB / ".claude" / "scripts" / "argus-prepare.py"
USAGE = HUB / "scripts" / "argus-usage.py"
FIX = HUB / "scripts" / "fixtures" / "argus" / "prepare"
TRANS = HUB / "scripts" / "fixtures" / "argus" / "transcripts" / "projects"
SKILL = HUB / ".claude" / "skills" / "argus-rubric" / "SKILL.md"
CONFIG = HUB / ".claude" / "skills" / "argus-rubric" / "config.md"
SCAN = HUB / ".claude" / "skills" / "argus-rubric" / "scan.md"
PLUGIN_PREPARE = HUB / "plugins" / "daedalus" / "scripts" / "argus-prepare.py"
AGENT_ARGUS = HUB / ".claude" / "agents" / "argus.md"
CMD_ARGUS = HUB / ".claude" / "commands" / "argus.md"

ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-argus-tests-")))
HOME = ROOT / "home"
HOME.mkdir(mode=0o700)
os.environ["HOME"] = str(HOME)
os.environ.pop("CLAUDE_PLUGIN_ROOT", None)


def run_py(script: Path, args: List[str], env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    if env:
        e.update(env)
    # -B: importing sibling modules (e.g. detect-stack from plugins/daedalus/scripts/) must not
    # leave __pycache__ that would fail build-plugin.sh --check.
    return subprocess.run(
        [sys.executable, "-I", "-B", str(script), *args],
        capture_output=True,
        text=True,
        env=e,
        cwd=str(HUB),
    )


def copy_bundle(dst: Path) -> Tuple[Path, Path]:
    bundle = dst / "bundle"
    checkout = dst / "checkout"
    shutil.copytree(FIX / "bundle", bundle)
    shutil.copytree(FIX / "checkout", checkout)
    return bundle, checkout


def prepare(bundle: Path, checkout: Path, extra: Optional[List[str]] = None, env: Optional[Dict[str, str]] = None,
            script: Optional[Path] = None) -> subprocess.CompletedProcess:
    args = [
        "--bundle", str(bundle),
        "--checkout", str(checkout),
        "--mode", "local",
        "--workspace", str(FIX / "workspace"),
        "--profile-packs", "python",
        "--stacks", "auto",
        "--domain", "none",
        "--house-rules", "docs/HOUSE_RULES.md",
        "--ignore", "**/package-lock.json,**/yarn.lock",
    ]
    if extra:
        # allow overrides: pass full replacement list via extra starting with flags
        args = extra
    return run_py(script or PREPARE, args, env=env)


def kv(stdout: str) -> Dict[str, str]:
    out = {}
    for line in stdout.splitlines():
        if line.startswith("WARNING"):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def warnings(stdout: str) -> List[str]:
    return [ln for ln in stdout.splitlines() if ln.startswith("WARNING")]


class PrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=str(ROOT)))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def test_prepare_01_rubric_parts_order(self) -> None:
        """prepare-01: rubric parts in order, markers, header."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout)
        self.assertEqual(done.returncode, 0, done.stderr)
        text = (bundle / "rubric.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- argus-rubric "), text[:200])
        self.assertIn("mode=local", text.splitlines()[0])
        markers = re.findall(r"<!-- rubric-part: ([^ ]+) -->", text)
        self.assertGreaterEqual(len(markers), 4)
        self.assertEqual(markers[0], "skills/argus-rubric/SKILL.md")
        self.assertEqual(markers[1], "skills/stacks/failure-modes.md")
        self.assertTrue(any(m.startswith("skills/stacks/python.md#Review") for m in markers), markers)
        self.assertEqual(markers[-1], "skills/argus-rubric/review-template.md")
        # Loading section must not appear in the assembled skill core
        skill_part = text.split("<!-- rubric-part: skills/argus-rubric/SKILL.md -->", 1)[1]
        skill_part = skill_part.split("<!-- rubric-part:", 1)[0]
        self.assertNotIn("## Loading", skill_part)
        self.assertIn("docs/HOUSE_RULES.md", text)

    def test_prepare_02_deterministic(self) -> None:
        """prepare-02: two runs give identical bytes."""
        b1, c1 = copy_bundle(self.tmp / "a")
        b2, c2 = copy_bundle(self.tmp / "b")
        d1 = prepare(b1, c1)
        d2 = prepare(b2, c2)
        self.assertEqual(d1.returncode, 0, d1.stderr)
        self.assertEqual(d2.returncode, 0, d2.stderr)
        self.assertEqual((b1 / "rubric.md").read_bytes(), (b2 / "rubric.md").read_bytes())
        self.assertEqual((b1 / "diff-index.tsv").read_bytes(), (b2 / "diff-index.tsv").read_bytes())

    def test_prepare_03_selection_rules(self) -> None:
        """prepare-03: profile packs, glob, signal; weak alone selects nothing."""
        bundle, checkout = copy_bundle(self.tmp)
        # fastapi signal in new_mod.py added lines should keep python; profile already has python
        done = prepare(bundle, checkout, extra=[
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(FIX / "workspace"), "--profile-packs", "",
            "--stacks", "auto", "--domain", "none", "--ignore", "",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        packs = set(kv(done.stdout).get("PACKS", "").split(",")) - {""}
        self.assertIn("python", packs)
        # weak-only: a .yaml file alone should not select node-js / web-frontend without strong match
        # (covered implicitly: no typescript files → those packs absent)
        self.assertNotIn("node-js", packs)

    def test_prepare_04_stacks_extra_unknown(self) -> None:
        """prepare-04: --stacks replaces; --extra-stacks adds; unknown warns."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout, extra=[
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(FIX / "workspace"), "--stacks", "go",
            "--extra-stacks", "python,not-a-real-pack", "--domain", "none",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        packs = kv(done.stdout).get("PACKS", "")
        self.assertEqual(set(packs.split(",")), {"go", "python"})
        self.assertTrue(any("not-a-real-pack" in w for w in warnings(done.stdout)), done.stdout)

    def test_prepare_05_ignore(self) -> None:
        """prepare-05: ignored file selects no pack, not uncovered, ignored=1."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout)
        self.assertEqual(done.returncode, 0, done.stderr)
        uncovered = kv(done.stdout).get("UNCOVERED", "")
        self.assertNotIn("package-lock.json", uncovered.split(","))
        index = (bundle / "diff-index.tsv").read_text(encoding="utf-8")
        lock_lines = [ln for ln in index.splitlines() if "package-lock.json" in ln]
        self.assertTrue(lock_lines)
        self.assertTrue(lock_lines[0].endswith("\t1"), lock_lines[0])

    def test_prepare_06_uncovered_generic(self) -> None:
        """prepare-06: uncovered file pulls _generic Review and is listed."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("src/rules.ex", kv(done.stdout).get("UNCOVERED", ""))
        text = (bundle / "rubric.md").read_text(encoding="utf-8")
        self.assertIn("skills/stacks/_generic.md#Review", text)

    def test_prepare_07_missing_domain_and_house(self) -> None:
        """prepare-07: missing domain and house rule; rubric still builds."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout, extra=[
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(FIX / "workspace"), "--stacks", "python",
            "--domain", "no-such-domain", "--house-rules", "docs/MISSING.md",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        out = kv(done.stdout)
        self.assertEqual(out.get("DOMAIN"), "missing")
        self.assertIn("docs/MISSING.md", out.get("MISSING", ""))
        self.assertTrue((bundle / "rubric.md").is_file())
        header = (bundle / "rubric.md").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("domain=missing", header)

    def test_prepare_08_diff_round_trip(self) -> None:
        """prepare-08: diff round-trip; A/M/D/R/binary/space; head_lines."""
        bundle, checkout = copy_bundle(self.tmp)
        done = prepare(bundle, checkout)
        self.assertEqual(done.returncode, 0, done.stderr)
        original = (bundle / "diff.patch").read_bytes()
        parts = sorted((bundle / "diff").glob("*.patch"))
        self.assertTrue(parts)
        rebuilt = b"".join(p.read_bytes() for p in parts)
        self.assertEqual(rebuilt, original)
        index = (bundle / "diff-index.tsv").read_text(encoding="utf-8").splitlines()[1:]
        by_path = {}
        for ln in index:
            cols = ln.split("\t")
            by_path[cols[1]] = cols
        self.assertEqual(by_path["src/new_mod.py"][2], "A")
        self.assertEqual(by_path["src/app.py"][2], "M")
        self.assertEqual(by_path["src/old_gone.py"][2], "D")
        self.assertEqual(by_path["src/old_gone.py"][6], "0")  # head_lines
        self.assertEqual(by_path["src/renamed_to.py"][2], "R")
        self.assertEqual(by_path["src/logo.png"][2], "binary")
        self.assertEqual(by_path["src/logo.png"][6], "-")
        self.assertIn("src/with space/note.txt", by_path)

    def test_prepare_08b_quoted_utf8_path(self) -> None:
        """prepare-08b: git-quoted UTF-8 path round-trips in the diff index."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("argus_prepare", PREPARE)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        self.assertEqual(
            mod.unquote_git_path('"a/caf\\303\\251.py"'),
            "a/café.py",
        )

        bundle, checkout = copy_bundle(self.tmp)
        cafe_rel = "src/café.py"
        (checkout / "src").mkdir(parents=True, exist_ok=True)
        (checkout / cafe_rel).write_text("x = 1\n", encoding="utf-8")
        # Literal git C-quoted octal escapes (é = U+00E9 → \303\251 in UTF-8).
        quoted_a = '"a/src/caf\\303\\251.py"'
        quoted_b = '"b/src/caf\\303\\251.py"'
        patch = (
            "diff --git {a} {b}\n"
            "new file mode 100644\n"
            "index 0000000..ccccccc\n"
            "--- /dev/null\n"
            "+++ {b}\n"
            "@@ -0,0 +1 @@\n"
            "+x = 1\n"
        ).format(a=quoted_a, b=quoted_b)
        (bundle / "diff.patch").write_text(patch, encoding="utf-8")
        done = prepare(bundle, checkout)
        self.assertEqual(done.returncode, 0, done.stderr)
        index = (bundle / "diff-index.tsv").read_text(encoding="utf-8").splitlines()[1:]
        by_path = {ln.split("\t")[1]: ln.split("\t") for ln in index}
        self.assertIn(cafe_rel, by_path)
        self.assertEqual(by_path[cafe_rel][2], "A")

    def test_prepare_09_scan_mode(self) -> None:
        """prepare-09: scan mode parts; no diff/."""
        bundle, checkout = copy_bundle(self.tmp)
        done = run_py(PREPARE, [
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "scan",
            "--workspace", str(FIX / "workspace"), "--stacks", "python",
            "--domain", "none",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        text = (bundle / "rubric.md").read_text(encoding="utf-8")
        self.assertIn("skills/argus-rubric/scan.md", text)
        self.assertIn("skills/argus-rubric/scan-template.md", text)
        self.assertIn("_generic.md#Review", text)
        self.assertFalse((bundle / "diff").exists())
        self.assertFalse((bundle / "diff-index.tsv").exists())

    def test_prepare_10_fence_heading(self) -> None:
        """prepare-10: ## inside a fence does not end a section."""
        # Import extract_section from the prepare module.
        import importlib.util
        spec = importlib.util.spec_from_file_location("argus_prepare", PREPARE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        text = (FIX / "fenced-section.md").read_text(encoding="utf-8")
        review = mod.extract_section(text, "Review")
        self.assertIn("## Not a real heading", review)
        self.assertIn("After fence.", review)
        self.assertNotIn("## Next", review)

    def test_prepare_11_plugin_copy(self) -> None:
        """prepare-11: plugin copy gives the same rubric."""
        if not PLUGIN_PREPARE.is_file():
            self.skipTest("plugins/daedalus not built yet")
        b1, c1 = copy_bundle(self.tmp / "hub")
        b2, c2 = copy_bundle(self.tmp / "plugin")
        d1 = prepare(b1, c1, script=PREPARE)
        d2 = prepare(b2, c2, script=PLUGIN_PREPARE)
        self.assertEqual(d1.returncode, 0, d1.stderr)
        self.assertEqual(d2.returncode, 0, d2.stderr)
        # Headers may differ only if domain paths differ; for domain=none they match.
        self.assertEqual((b1 / "rubric.md").read_bytes(), (b2 / "rubric.md").read_bytes())

    def test_prepare_12_domain_lookup(self) -> None:
        """prepare-12: HOME vs workspace domain lookup order."""
        bundle, checkout = copy_bundle(self.tmp)
        # Fake HOME with domain pack; plugin-layout root = HUB (.claude)
        home_dom = HOME / ".claude" / "skills" / "argus-rubric" / "domains"
        home_dom.mkdir(parents=True, exist_ok=True)
        (home_dom / "acme.md").write_text("# home domain\n", encoding="utf-8")

        # 1) only under HOME, workspace without the pack
        empty_ws = self.tmp / "empty-ws"
        empty_ws.mkdir()
        done = run_py(PREPARE, [
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(empty_ws), "--stacks", "python", "--domain", "acme",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        out = kv(done.stdout)
        self.assertEqual(out.get("DOMAIN"), "loaded")
        self.assertTrue(out.get("DOMAIN_PATH", "").startswith("~/"), out)
        header = (bundle / "rubric.md").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("domain=loaded:~/", header)

        # 2) workspace wins over HOME
        done2 = run_py(PREPARE, [
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(FIX / "workspace"), "--stacks", "python", "--domain", "acme",
        ])
        self.assertEqual(done2.returncode, 0, done2.stderr)
        out2 = kv(done2.stdout)
        self.assertEqual(out2.get("DOMAIN"), "loaded")
        self.assertTrue(out2.get("DOMAIN_PATH", "").startswith("<workspace>/"), out2)
        body = (bundle / "rubric.md").read_text(encoding="utf-8")
        self.assertIn("# workspace domain", body)

        # 3) neither → missing
        (home_dom / "acme.md").unlink()
        done3 = run_py(PREPARE, [
            "--bundle", str(bundle), "--checkout", str(checkout), "--mode", "local",
            "--workspace", str(empty_ws), "--stacks", "python", "--domain", "acme",
        ])
        self.assertEqual(done3.returncode, 0, done3.stderr)
        self.assertEqual(kv(done3.stdout).get("DOMAIN"), "missing")


class SkillTests(unittest.TestCase):
    def test_skill_01_headings_partition(self) -> None:
        """skill-01: every pre-split heading is in exactly one of the three files."""
        headings = [ln.strip() for ln in (FIX / "headings.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        files = {
            "SKILL.md": SKILL.read_text(encoding="utf-8"),
            "config.md": CONFIG.read_text(encoding="utf-8"),
            "scan.md": SCAN.read_text(encoding="utf-8"),
        }
        for h in headings:
            hits = [name for name, text in files.items() if re.search(r"^" + re.escape(h) + r"\s*$", text, re.M)]
            self.assertEqual(len(hits), 1, "{0} found in {1}".format(h, hits))

    def test_refs_01_no_stale_pointers(self) -> None:
        """refs-01: no reference to Configuration or Scan mode points at SKILL.md."""
        # Search .claude, ARCHITECTURE.md, README.md for stale pointers.
        roots = [HUB / ".claude", HUB / "ARCHITECTURE.md", HUB / "README.md"]
        bad = []
        pat = re.compile(
            r"(Configuration section of [`']?SKILL\.md|Scan mode section of [`']?SKILL\.md|"
            r"SKILL\.md[^\n]{0,80}(Configuration|Scan mode)|"
            r"argus-rubric/SKILL\.md[^\n]{0,40}(Configuration|Scan mode))",
            re.I,
        )
        for root in roots:
            paths = [root] if root.is_file() else list(root.rglob("*"))
            for path in paths:
                if not path.is_file():
                    continue
                try:
                    rel = path.relative_to(HUB)
                except ValueError:
                    rel = path
                if "fixtures" in rel.parts or "worktrees" in rel.parts or rel.parts[:1] == ("plugins",):
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    if pat.search(line) and "config.md" not in line and "scan.md" not in line:
                        bad.append("{0}:{1}:{2}".format(rel, i, line.strip()[:120]))
        self.assertEqual(bad, [], "\n".join(bad))

    def test_refs_02_plugin_prepare_path(self) -> None:
        """refs-02: plugin /argus and /argus-scan pin prepare to CLAUDE_PLUGIN_ROOT (AC-14 / rework AC-1)."""
        needle = "${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py"
        for name in ("argus.md", "argus-scan.md"):
            path = HUB / "plugins" / "daedalus" / "commands" / name
            self.assertTrue(path.is_file(), "missing {0}".format(path))
            text = path.read_text(encoding="utf-8")
            self.assertIn(needle, text, "{0} must contain {1}".format(name, needle))


class RoleTests(unittest.TestCase):
    def test_role_01_one_rubric_read(self) -> None:
        """role-01: role + /argus encode one-rubric-read and manual fallback (AC-6)."""
        agent = AGENT_ARGUS.read_text(encoding="utf-8")
        cmd = CMD_ARGUS.read_text(encoding="utf-8")
        self.assertRegex(agent, r"read it\s+\*\*once\*\*|read it once", re.I)
        self.assertIn("Rubric: manual", cmd)
        self.assertRegex(cmd, r"Read rubric\.md once", re.I)

    def test_role_02_scoped_reads(self) -> None:
        """role-02: role encodes scoped-read rules (AC-7)."""
        agent = AGENT_ARGUS.read_text(encoding="utf-8")
        self.assertIn("diff-index.tsv", agent)
        self.assertIn("±40", agent)
        self.assertIn("head_lines", agent)
        self.assertRegex(agent, r"head_lines\s*≤\s*400|head_lines.*≤ 400")

    def test_role_03_soft_turn_budget(self) -> None:
        """role-03: role encodes soft turn budget and not_reviewed (AC-8)."""
        agent = AGENT_ARGUS.read_text(encoding="utf-8")
        self.assertRegex(agent, r"≤\s*30")
        self.assertRegex(agent, r"≤\s*45")
        self.assertIn("not_reviewed", agent)
        self.assertRegex(agent, r"1,?500|1500")


class UsageTests(unittest.TestCase):
    def test_usage_01_expected_json(self) -> None:
        """usage-01: fixture transcripts → expected JSON fields."""
        done = run_py(USAGE, ["--projects", str(TRANS), "--json"])
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        ids = {r["id"]: r for r in data}
        self.assertIn("aaaaaaaa", ids)
        self.assertIn("bbbbbbbb", ids)
        a = ids["aaaaaaaa"]
        self.assertEqual(a["turns"], 3)
        self.assertEqual(a["rubric_source_reads"], 2)
        self.assertEqual(a["rubric_md_reads"], 0)
        self.assertEqual(a["reread_ranges"], 1)
        b = ids["bbbbbbbb"]
        self.assertEqual(b["rubric_md_reads"], 1)
        self.assertEqual(b["rubric_source_reads"], 0)
        self.assertEqual(b["reread_ranges"], 0)
        self.assertEqual(b["agent_type"], "daedalus:argus")

    def test_usage_02_canary_absent(self) -> None:
        """usage-02: canary in a tool result never appears in the output."""
        canary = (FIX / "canary.txt").read_text(encoding="utf-8").strip()
        done = run_py(USAGE, ["--projects", str(TRANS), "--json"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(canary, done.stdout)
        self.assertNotIn(canary, done.stderr)
        done2 = run_py(USAGE, ["--projects", str(TRANS)])
        self.assertNotIn(canary, done2.stdout)
        self.assertNotIn(canary, done2.stderr)

    def test_usage_03_filters_and_hunk_windows(self) -> None:
        """usage-03: --projects scoped; --since/--until; two hunk windows not a re-read."""
        done = run_py(USAGE, [
            "--projects", str(TRANS),
            "--since", "2026-11-24T00:00:00Z",
            "--until", "2026-11-25T20:05:00Z",
            "--json",
        ])
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        ids = {r["id"] for r in data}
        self.assertIn("aaaaaaaa", ids)
        self.assertIn("bbbbbbbb", ids)
        self.assertNotIn("cccccccc", ids)  # after until
        # hunk windows
        b = next(r for r in data if r["id"] == "bbbbbbbb")
        self.assertEqual(b["reread_ranges"], 0)
        # --projects only the given folder: empty dir → no runs
        empty = ROOT / "empty-projects"
        empty.mkdir(exist_ok=True)
        done2 = run_py(USAGE, ["--projects", str(empty), "--json"])
        self.assertEqual(done2.returncode, 0, done2.stderr)
        self.assertEqual(json.loads(done2.stdout), [])


def main() -> int:
    verbosity = 2 if "-v" in sys.argv else 1
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    shutil.rmtree(str(ROOT), ignore_errors=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
PY
