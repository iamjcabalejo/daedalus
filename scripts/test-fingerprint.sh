#!/usr/bin/env bash
# Tests for the source fingerprint and evidence records (plan daedalus-hardening-p1b, chunk 3: AC-11 and AC-12, T10
# and T11). Python unittest, standard library only; no network, no model. The fingerprint tests build real git
# repositories in temporary folders, so they need `git` and a writable temp folder (run them outside a read-only
# sandbox).
#
#   scripts/test-fingerprint.sh                  run every test; exit 1 on any failure
#   scripts/test-fingerprint.sh -v               verbose unittest output
#   scripts/test-fingerprint.sh --print-expected print the fixture's digests as JSON (the maintainer runs this on macOS
#                                                and commits the result as scripts/fixtures/fingerprint/expected.json)
#   FINGERPRINT_PERF_FILES=20000 scripts/test-fingerprint.sh   size of the synthetic perf repository (default 5000)
#
# Test ids (grep for them): U-fp-01..14 (AC-11: staged vs unstaged deletion equal (PF-1), staged vs unstaged edit
# equal, untracked included, ignored excluded, the section 6.10 exclusions and extra_exclusions, symlink not
# followed, executable bit, per-root digests, rev mode, clean checkout equals --rev HEAD, unmerged refusal, CRLF
# clean filter applied, index and objects not written, GIT_OPTIONAL_LOCKS and quotepath on every git call),
# U-fp-clean-equal-01 (the fixture, clean checkout), U-fp-helpers-01..04 (entries, diff_entries, paths_digest,
# odd paths and gitlinks, CLI), G-fingerprint-repro-01 (the fixture's committed digest, computed on the maintainer's
# macOS machine, recomputed on Linux in CI), P-fingerprint-perf-01 (a report, not a gate: the hub tree and a
# synthetic repository), U-evidence-digest-01..08 (AC-12: write-once, class not settable, freshness per field and per
# root, legacy never fresh, head scope over a dirty tree stale, load_all).
#
# The fixture: scripts/fixtures/fingerprint/tree/ is copied to a temporary folder and turned into a git repository
# at test time. Files git would treat specially (.gitignore, .gitattributes) are stored as dot-gitignore and
# dot-gitattributes; the executable bit, the symlink, the CRLF file and the ignored file are created by the builder,
# so the digest never depends on how the hub itself was checked out.
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations  # Python 3.8+

import hashlib, json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
ARTIFACTS_CLI = SCRIPTS / "artifacts.py"
FIXTURE = HUB / "scripts" / "fixtures" / "fingerprint"
sys.path.insert(0, str(SCRIPTS))

ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-fingerprint-tests-")))
# Isolate git from the maintainer's configuration (autocrlf, hooks, templates) before importing the library.
for name in ("CLAUDE_PROJECT_DIR", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OPTIONAL_LOCKS"):
    os.environ.pop(name, None)
os.environ.update({"HOME": str(ROOT / "home"), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "T",
                   "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                   "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z", "DAEDALUS_HOME": str(ROOT / "daedalus-home")})
(ROOT / "home").mkdir()
from lib import artifacts, evidence, fingerprint, gitutil  # noqa: E402
from lib.artifacts import ArtifactError  # noqa: E402
from lib.version import DAEDALUS_VERSION  # noqa: E402


def git(repo: Path, *args: str, check: bool = True, input_text: Optional[str] = None) -> str:
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, input=input_text, timeout=120)
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "core.autocrlf", "false")
    git(path, "config", "core.filemode", "true")
    return path


def write(repo: Path, rel: str, text: str = "x\n") -> Path:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))
    return target


def commit_all(repo: Path, message: str = "c") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def build_fixture_repo(dest: Path) -> Path:
    shutil.copytree(str(FIXTURE / "tree"), str(dest), symlinks=True)
    os.rename(str(dest / "dot-gitignore"), str(dest / ".gitignore"))
    os.rename(str(dest / "dot-gitattributes"), str(dest / ".gitattributes"))
    os.chmod(str(dest / "bin" / "run.sh"), 0o755)
    (dest / "crlf.txt").write_bytes(b"line one\r\nline two\r\nline three\r\n")
    os.symlink("README.md", str(dest / "link-to-readme"))
    (dest / "build").mkdir()
    (dest / "build" / "output.log").write_text("ignored\n", encoding="utf-8")
    git(dest, "init", "-q", "-b", "main")
    git(dest, "config", "core.autocrlf", "false")
    git(dest, "config", "core.filemode", "true")
    commit_all(dest, "fixture")
    return dest


FIXTURE_ROOTS = [".", "src"]


def fixture_digests(repo: Path) -> Dict[str, Any]:
    result = fingerprint.source(repo, FIXTURE_ROOTS)
    return {"fixture": "scripts/fixtures/fingerprint/tree", "roots_asked": FIXTURE_ROOTS, "files": len(result.entries),
            "overall": result.overall, "roots": result.roots}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def repo(self, name: str = "repo", files: Optional[Dict[str, str]] = None) -> Path:
        repo = init_repo(self.tmp / name)
        for rel, text in (files or {"a.txt": "a\n", "b.txt": "b\n", "src/c.py": "c = 1\n", "docs/plans/p.md": "plan\n"}).items():
            write(repo, rel, text)
        commit_all(repo)
        return repo

    def overall(self, repo: Path, **kw: Any) -> str:
        return fingerprint.source(repo, **kw).overall

    def cli(self, *args: str, cwd: Optional[Path] = None, expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, "-I", "-B", str(ARTIFACTS_CLI), *args], capture_output=True, text=True,
                              cwd=str(cwd or self.tmp), env=dict(os.environ), timeout=120)
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr + done.stdout)
        return done


# ---------------------------------------------------------------- AC-11: the source fingerprint

class FingerprintTests(Case):
    def test_U_fp_01_staged_and_unstaged_deletion_are_equal(self) -> None:           # PF-1: no tombstones
        repo = self.repo()
        before = self.overall(repo)
        (repo / "b.txt").unlink()
        unstaged = self.overall(repo)
        git(repo, "rm", "-q", "--cached", "b.txt")                                   # now staged too
        staged = self.overall(repo)
        self.assertEqual(unstaged, staged)
        self.assertNotEqual(unstaged, before)
        self.assertNotIn("b.txt", [e[2] for e in fingerprint.source(repo).entries])
        other = self.repo("other", {"a.txt": "a\n", "src/c.py": "c = 1\n", "docs/plans/p.md": "plan\n"})
        self.assertEqual(self.overall(other), unstaged)                              # same files, same digest
        git(repo, "reset", "-q", "--hard")                                           # deleting then restoring is a no-op
        self.assertEqual(self.overall(repo), before)

    def test_U_fp_02_staged_and_unstaged_edit_are_equal(self) -> None:
        repo = self.repo()
        before = self.overall(repo)
        write(repo, "a.txt", "a changed\n")
        unstaged = self.overall(repo)
        git(repo, "add", "a.txt")
        self.assertEqual(self.overall(repo), unstaged)
        git(repo, "commit", "-q", "-m", "edit")
        self.assertEqual(self.overall(repo), unstaged)
        self.assertNotEqual(unstaged, before)
        write(repo, "a.txt", "a\n")                                                  # back to the original bytes
        self.assertEqual(self.overall(repo), before)

    def test_U_fp_03_untracked_files_are_included(self) -> None:
        repo = self.repo()
        before = self.overall(repo)
        write(repo, "new/file.txt", "new\n")
        untracked = self.overall(repo)
        self.assertNotEqual(untracked, before)
        self.assertIn("new/file.txt", [e[2] for e in fingerprint.source(repo).entries])
        git(repo, "add", "new/file.txt")
        self.assertEqual(self.overall(repo), untracked)

    def test_U_fp_04_ignored_files_are_excluded(self) -> None:
        repo = self.repo(files={"a.txt": "a\n", ".gitignore": "*.log\nbuild/\n"})
        before = self.overall(repo)
        write(repo, "debug.log", "noise\n")
        write(repo, "build/out.bin", "noise\n")
        self.assertEqual(self.overall(repo), before)
        write(repo, "debug.txt", "kept\n")
        self.assertNotEqual(self.overall(repo), before)

    def test_U_fp_05_only_the_section_610_exclusions_and_extra_exclusions(self) -> None:
        repo = self.repo(files={"a.txt": "a\n", "docs/plans/p.md": "plan\n", "docs/guide.md": "g\n"})
        before = self.overall(repo)
        for rel in ("docs/reviews/r.md", "docs/reviews/deep/r.json", "docs/qa/q.md", "docs/traces/t.md",
                    "docs/scans/s.md", ".workflow/runs/20261201/state.json"):
            write(repo, rel, "generated\n")
        self.assertEqual(self.overall(repo), before, "the section 6.10 list is excluded")
        git(repo, "add", "-f", "docs/reviews/r.md")                                  # tracked, then edited: still excluded
        write(repo, "docs/reviews/r.md", "edited\n")
        self.assertEqual(self.overall(repo), before)
        for rel in ("docs/plans/p.md", "docs/guide.md", ".workflow/config.yml", ".workflow/profile.json"):
            with self.subTest(rel):
                write(repo, rel, "changed\n")
                self.assertNotEqual(self.overall(repo), before, f"{rel} is part of the tree")
                if rel.startswith(".workflow"):
                    (repo / rel).unlink()                                            # untracked: remove it again
                else:
                    git(repo, "checkout", "-q", "--", rel)
                self.assertEqual(self.overall(repo), before)
        # extra_exclusions apply to that call only
        write(repo, "docs/plans/p.md", "plan edited\n")
        full = self.overall(repo)
        without_plans = self.overall(repo, extra_exclusions=["docs/plans/**"])
        git(repo, "checkout", "-q", "--", "docs/plans/p.md")
        self.assertEqual(self.overall(repo, extra_exclusions=["docs/plans/**"]), without_plans)
        self.assertNotEqual(full, without_plans)
        self.assertEqual(self.overall(repo, extra_exclusions=["docs/plans/**"]), without_plans)
        self.assertNotIn("docs/plans/p.md", [e[2] for e in fingerprint.source(repo, extra_exclusions=["docs/plans/**"]).entries])
        self.assertIn("docs/plans/p.md", [e[2] for e in fingerprint.source(repo).entries])     # default list unchanged

    def test_U_fp_06_symlinks_are_hashed_as_link_text_and_never_followed(self) -> None:
        repo = self.repo()
        outside = self.tmp / "outside.txt"
        outside.write_text("secret one\n", encoding="utf-8")
        os.symlink(str(outside), str(repo / "ext-link"))
        os.symlink("a.txt", str(repo / "rel-link"))
        os.symlink("missing-target", str(repo / "dangling"))
        os.symlink("src", str(repo / "dir-link"))
        first = fingerprint.source(repo)
        entries = {e[2]: e for e in first.entries}
        text_blob = hashlib.sha1(b"blob %d\0" % len(str(outside).encode()) + str(outside).encode()).hexdigest()
        self.assertEqual(entries["ext-link"], ("120000", text_blob, "ext-link"))
        self.assertEqual(entries["rel-link"][0], "120000")
        self.assertEqual(entries["rel-link"][1], hashlib.sha1(b"blob 5\0a.txt").hexdigest())
        self.assertIn("dangling", entries)
        self.assertNotIn("dir-link/c.py", entries)                                   # a link to a folder isn't walked
        outside.write_text("secret two\n", encoding="utf-8")                         # the target changes: no effect
        write(repo, "a.txt", "a edited\n")                                           # a.txt changes its own entry only
        second = fingerprint.source(repo)
        changed = fingerprint.diff_entries(first, second)
        self.assertEqual(changed, {"added": [], "modified": ["a.txt"], "deleted": []})
        git(repo, "add", "-A")                                                       # git stores the same blobs
        self.assertEqual(fingerprint.source(repo).overall, second.overall)
        commit_all(repo)
        self.assertEqual(fingerprint.source(repo, rev="HEAD").overall, second.overall)

    def test_U_fp_07_the_executable_bit_is_part_of_the_entry(self) -> None:
        repo = self.repo(files={"run.sh": "#!/bin/sh\n", "a.txt": "a\n"})
        before = fingerprint.source(repo)
        self.assertEqual({e[2]: e[0] for e in before.entries}["run.sh"], "100644")
        os.chmod(str(repo / "run.sh"), 0o755)
        after = fingerprint.source(repo)
        self.assertEqual({e[2]: e[0] for e in after.entries}["run.sh"], "100755")
        self.assertNotEqual(after.overall, before.overall)
        self.assertEqual(fingerprint.diff_entries(before, after)["modified"], ["run.sh"])
        git(repo, "add", "run.sh")                                                   # staged: same digest
        self.assertEqual(fingerprint.source(repo).overall, after.overall)
        commit_all(repo)
        self.assertEqual(fingerprint.source(repo, rev="HEAD").overall, after.overall)
        os.chmod(str(repo / "run.sh"), 0o644)
        self.assertEqual(fingerprint.source(repo).overall, before.overall)

    def test_U_fp_08_per_root_digests(self) -> None:
        repo = self.repo(files={"web/a.js": "a\n", "api/b.py": "b\n", "README.md": "r\n"})
        base = fingerprint.source(repo, ["web", "api", "."])
        self.assertEqual(set(base.roots), {"web", "api", "."})
        self.assertEqual(base.roots["."], base.overall)
        write(repo, "api/b.py", "b2\n")
        api = fingerprint.source(repo, ["web", "api", "./"])
        self.assertEqual(api.roots["web"], base.roots["web"])
        self.assertNotEqual(api.roots["api"], base.roots["api"])
        self.assertNotEqual(api.roots["."], base.roots["."])
        write(repo, "README.md", "r2\n")                                             # outside both roots
        top = fingerprint.source(repo, ["web", "api"])
        self.assertEqual((top.roots["web"], top.roots["api"]), (api.roots["web"], api.roots["api"]))
        self.assertNotEqual(top.overall, api.overall)
        self.assertEqual(fingerprint.source(repo).roots, {".": fingerprint.source(repo).overall})
        # a root's digest doesn't depend on its sibling named like a prefix ("web" vs "web-extra")
        write(repo, "web-extra/x.js", "x\n")
        extra = fingerprint.source(repo, ["web"])
        self.assertEqual(extra.roots["web"], top.roots["web"])

    def test_U_fp_09_rev_mode(self) -> None:
        repo = self.repo()
        first = self.overall(repo)
        first_sha = git(repo, "rev-parse", "HEAD").strip()
        write(repo, "a.txt", "second\n")
        write(repo, "docs/reviews/r.md", "r\n")
        git(repo, "add", "-f", "-A")
        git(repo, "commit", "-q", "-m", "two")
        self.assertEqual(self.overall(repo, rev=first_sha), first)
        self.assertEqual(self.overall(repo, rev="HEAD~1"), first)
        self.assertNotEqual(self.overall(repo, rev="HEAD"), first)
        self.assertNotIn("docs/reviews/r.md", [e[2] for e in fingerprint.source(repo, rev="HEAD").entries])
        write(repo, "a.txt", "dirty\n")                                              # rev mode ignores the working tree
        self.assertEqual(self.overall(repo, rev=first_sha), first)
        self.assertEqual(fingerprint.source(repo, ["src"], rev="HEAD").roots.keys(), {"src"})
        with self.assertRaises(fingerprint.FingerprintError) as caught:
            fingerprint.source(repo, rev="no-such-rev")
        self.assertEqual(caught.exception.code, "E_FP_REV")

    def test_U_fp_10_a_clean_checkout_equals_rev_head(self) -> None:
        repo = self.repo()
        self.assertEqual(self.overall(repo), self.overall(repo, rev="HEAD"))
        write(repo, "a.txt", "dirty\n")
        self.assertNotEqual(self.overall(repo), self.overall(repo, rev="HEAD"))
        git(repo, "checkout", "-q", "--", "a.txt")
        self.assertEqual(fingerprint.source(repo).entries, fingerprint.source(repo, rev="HEAD").entries)

    def test_U_fp_clean_equal_01_the_fixture_clean_checkout_equals_rev_head(self) -> None:
        repo = build_fixture_repo(self.tmp / "fx")
        self.assertEqual(fingerprint.source(repo, FIXTURE_ROOTS), fingerprint.source(repo, FIXTURE_ROOTS, rev="HEAD"))

    def test_U_fp_11_unmerged_entries_are_refused(self) -> None:
        repo = self.repo(files={"a.txt": "base\n"})
        git(repo, "checkout", "-q", "-b", "side")
        write(repo, "a.txt", "side\n")
        commit_all(repo, "side")
        git(repo, "checkout", "-q", "main")
        write(repo, "a.txt", "main\n")
        commit_all(repo, "main")
        git(repo, "merge", "side", check=False)
        self.assertIn("a.txt", git(repo, "diff", "--name-only", "--diff-filter=U"))
        with self.assertRaises(fingerprint.FingerprintError) as caught:
            fingerprint.source(repo)
        self.assertEqual(caught.exception.code, "E_FP_UNMERGED")
        self.assertIn("a.txt", caught.exception.message)
        done = self.cli("fingerprint", "--repo", str(repo), expect=3)
        self.assertIn("E_FP_UNMERGED", done.stderr)
        self.assertEqual(json.loads(done.stdout)["error"]["code"], "E_FP_UNMERGED")
        self.assertEqual(self.overall(repo, rev="HEAD"), self.overall(repo, rev="HEAD"))   # rev mode has no index

    def test_U_fp_12_the_repository_clean_filter_is_applied(self) -> None:
        repo = init_repo(self.tmp / "crlf")
        write(repo, ".gitattributes", "*.txt text eol=lf\nraw.dat -text\n")
        (repo / "doc.txt").write_bytes(b"one\r\ntwo\r\n")
        (repo / "raw.dat").write_bytes(b"one\r\ntwo\r\n")
        commit_all(repo)
        entries = {e[2]: e for e in fingerprint.source(repo).entries}
        lf = git(repo, "hash-object", "--stdin", input_text="one\ntwo\n").strip()
        crlf = hashlib.sha1(b"blob 10\0one\r\ntwo\r\n").hexdigest()
        self.assertEqual(entries["doc.txt"][1], lf, "CRLF is normalized as `git add` would")
        self.assertEqual(entries["raw.dat"][1], crlf, "a -text file keeps its bytes")
        self.assertEqual(fingerprint.source(repo).overall, fingerprint.source(repo, rev="HEAD").overall)
        (repo / "doc.txt").write_bytes(b"one\ntwo\n")                                # an LF checkout: the same digest
        self.assertEqual(fingerprint.source(repo).overall, fingerprint.source(repo, rev="HEAD").overall)
        (repo / "doc.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")                   # stat-dirty and really changed
        self.assertNotEqual(fingerprint.source(repo).overall, fingerprint.source(repo, rev="HEAD").overall)

    def test_U_fp_13_neither_the_index_nor_the_object_store_is_written(self) -> None:
        repo = self.repo()
        write(repo, "a.txt", "dirty\n")                                              # forces hash-object
        write(repo, "untracked.txt", "u\n")
        os.utime(str(repo / "b.txt"), (1, 1))                                        # stat-dirty tracked file

        def snapshot() -> Dict[str, Any]:
            index = repo / ".git" / "index"
            return {"index": index.read_bytes(), "mtime": index.stat().st_mtime_ns,
                    "refs": git(repo, "for-each-ref"), "objects": git(repo, "count-objects", "-v"),
                    "files": sorted(str(p.relative_to(repo / ".git")) for p in (repo / ".git").rglob("*")
                                    if p.is_file() and p.name != "index.lock")}

        before = snapshot()
        fingerprint.source(repo)
        fingerprint.source(repo, rev="HEAD")
        self.cli("fingerprint", "--repo", str(repo))
        self.assertEqual(snapshot(), before)
        self.assertFalse((repo / ".git" / "index.lock").exists())

    def test_U_fp_14_git_runs_with_optional_locks_off_and_quotepath_off(self) -> None:
        repo = self.repo()
        write(repo, "dirty.txt", "d\n")
        log = self.tmp / "git-calls.log"
        real = shutil.which("git")
        fake_dir = self.tmp / "fakebin"
        fake_dir.mkdir()
        fake = fake_dir / "git"
        fake.write_text(f'#!/bin/sh\nprintf \'%s|%s\\n\' "$GIT_OPTIONAL_LOCKS" "$*" >> "{log}"\nexec "{real}" "$@"\n',
                        encoding="utf-8")
        fake.chmod(0o755)
        env = {"PATH": f"{fake_dir}{os.pathsep}{os.environ['PATH']}", "GIT_OPTIONAL_LOCKS": "1"}   # the caller's value loses
        with mock.patch.dict(os.environ, env):
            fingerprint.source(repo)
            fingerprint.source(repo, rev="HEAD")
        calls = log.read_text(encoding="utf-8").strip().splitlines()
        self.assertGreaterEqual(len(calls), 6)
        for line in calls:
            self.assertTrue(line.startswith("0|-c core.quotepath=off "), line)
        self.assertTrue(any(" ls-files -s -v -z" in c for c in calls))
        self.assertTrue(any(" hash-object --stdin-paths" in c for c in calls))        # the dirty file was hashed
        self.assertFalse(any(" add" in c or "update-index" in c or "commit" in c or " write" in c for c in calls))


class FingerprintHelpers(Case):
    def test_U_fp_helpers_01_entries_diff_and_paths_digest(self) -> None:
        repo = self.repo(files={"src/a.py": "a\n", "src/b.py": "b\n", "tests/t.py": "t\n", "README.md": "r\n"})
        first = fingerprint.source(repo)
        self.assertEqual([e[2] for e in first.entries], sorted(e[2] for e in first.entries))
        self.assertTrue(all(len(e) == 3 and len(e[1]) == 40 for e in first.entries))
        write(repo, "src/a.py", "a2\n")
        write(repo, "src/new.py", "n\n")
        (repo / "README.md").unlink()
        second = fingerprint.source(repo)
        self.assertEqual(fingerprint.diff_entries(first, second),
                         {"added": ["src/new.py"], "modified": ["src/a.py"], "deleted": ["README.md"]})
        self.assertEqual(fingerprint.diff_entries(second, second), {"added": [], "modified": [], "deleted": []})
        digest_a = fingerprint.paths_digest(repo, ["tests"])
        self.assertEqual(digest_a, fingerprint.paths_digest(repo, ["tests/t.py"]))
        self.assertEqual(digest_a, fingerprint.paths_digest(repo, ["./tests/"]))
        self.assertEqual(fingerprint.paths_digest(repo, ["tests/*.py"]), digest_a)
        write(repo, "src/b.py", "b2\n")                                              # unrelated: same digest
        self.assertEqual(fingerprint.paths_digest(repo, ["tests"]), digest_a)
        write(repo, "tests/t.py", "t2\n")
        self.assertNotEqual(fingerprint.paths_digest(repo, ["tests"]), digest_a)
        (repo / "tests" / "t.py").unlink()                                           # deleting a test changes the digest
        self.assertNotEqual(fingerprint.paths_digest(repo, ["tests"]), digest_a)
        write(repo, "docs/reviews/r.md", "r\n")                                      # paths_digest applies no 6.10 exclusion
        self.assertNotEqual(fingerprint.paths_digest(repo, ["docs/reviews"]), fingerprint.paths_digest(repo, ["nothing"]))

    def test_U_fp_helpers_02_odd_paths_and_gitlinks(self) -> None:
        repo = self.repo()
        for rel in ("with space.txt", "quote\"d.txt", "new\nline.txt", "dönerstag.txt", "-dash.txt"):
            write(repo, rel, "odd " + rel + "\n")
        git(repo, "update-index", "--add", "--cacheinfo", "160000," + "a" * 40 + ",vendor/sub")   # a gitlink, no checkout
        found = fingerprint.source(repo)
        by_path = {e[2]: e for e in found.entries}
        for rel in ("with space.txt", "quote\"d.txt", "new\nline.txt", "dönerstag.txt", "-dash.txt"):
            expected = git(repo, "hash-object", "--stdin", "--path=" + rel, input_text="odd " + rel + "\n").strip()
            self.assertEqual(by_path[rel][1], expected, rel)
        self.assertEqual(by_path["vendor/sub"], ("160000", "a" * 40, "vendor/sub"))
        git(repo, "commit", "-q", "-m", "odd", "-a", check=False)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "odd")
        self.assertEqual(fingerprint.source(repo), fingerprint.source(repo, rev="HEAD"))

    def test_U_fp_helpers_03_subdirectory_and_missing_repo(self) -> None:
        repo = self.repo()
        self.assertEqual(self.overall(repo / "src"), self.overall(repo))              # resolved to the top level
        with self.assertRaises(fingerprint.FingerprintError) as caught:
            fingerprint.source(self.tmp)
        self.assertEqual(caught.exception.code, "E_FP_GIT")
        self.assertEqual(self.cli("fingerprint", "--repo", str(self.tmp), expect=4).returncode, 4)

    def test_U_fp_helpers_04_cli_output(self) -> None:
        repo = self.repo(files={"web/a.js": "a\n", "README.md": "r\n"})
        out = json.loads(self.cli("fingerprint", "--repo", str(repo), "--root", "web").stdout)
        direct = fingerprint.source(repo, ["web"])
        self.assertEqual((out["overall"], out["roots"], out["files"], out["scope"]),
                         (direct.overall, direct.roots, 2, "working-tree"))
        rev = json.loads(self.cli("fingerprint", "--repo", str(repo), "--rev", "HEAD", "--entries").stdout)
        self.assertEqual(rev["scope"], "rev")
        self.assertEqual([e[2] for e in rev["entries"]], ["README.md", "web/a.js"])
        out2 = json.loads(self.cli("fingerprint", "--repo", str(repo), "--exclude", "web/**").stdout)
        self.assertEqual(out2["files"], 1)
        (repo / ".workflow").mkdir()                                                  # roots come from the profile
        (repo / ".workflow" / "profile.json").write_text(json.dumps({"roots": [{"path": "web"}, {"path": "."}]}), encoding="utf-8")
        profiled = json.loads(self.cli("fingerprint", "--repo", str(repo)).stdout)
        self.assertEqual(set(profiled["roots"]), {"web", "."})


class Reproducibility(Case):
    def test_G_fingerprint_repro_01_the_fixture_digest_is_the_committed_one(self) -> None:
        expected = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))
        repo = build_fixture_repo(self.tmp / "fx")
        found = fixture_digests(repo)
        self.assertEqual(found, expected,
                         "the fixture's digest changed; if the change is intended, the maintainer reruns "
                         "`scripts/test-fingerprint.sh --print-expected` on macOS and commits expected.json")
        entries = {e[2]: e for e in fingerprint.source(repo).entries}
        self.assertEqual(entries["bin/run.sh"][0], "100755")
        self.assertEqual(entries["link-to-readme"][0], "120000")
        self.assertNotIn("build/output.log", entries)                                  # ignored
        self.assertNotIn("docs/reviews/old-review.md", entries)                        # excluded
        self.assertNotIn("docs/qa/old-qa.md", entries)
        self.assertIn("docs/plans/feature.md", entries)
        self.assertEqual(entries["crlf.txt"][1], git(repo, "hash-object", "--stdin", input_text="line one\nline two\nline three\n").strip())
        self.assertGreaterEqual(len(entries), 25)


class Perf(Case):
    def test_P_fingerprint_perf_01_report(self) -> None:
        """A report, not a gate (plan 3.8: target <= 1 s warm for 20,000 tracked files). It only fails when the
        digest isn't stable between runs."""
        count = int(os.environ.get("FINGERPRINT_PERF_FILES", "5000"))
        repo = init_repo(self.tmp / "synthetic")
        for index in range(count):
            target = repo / f"pkg{index % 50:02d}" / f"mod{index // 50:03d}.py"
            target.parent.mkdir(exist_ok=True)
            target.write_text(f"VALUE = {index}\n" * 12, encoding="utf-8")
        commit_all(repo, "synthetic")
        lines = []

        def timed(label: str, **kw: Any) -> str:
            started = time.perf_counter()
            digest_ = fingerprint.source(repo, **kw).overall
            lines.append(f"{label}: {time.perf_counter() - started:.2f}s")
            return digest_

        first = timed(f"synthetic {count} files, clean, first run")
        second = timed(f"synthetic {count} files, clean, warm")
        rev = timed(f"synthetic {count} files, --rev HEAD")
        for index in range(0, 100):
            (repo / f"pkg{index % 50:02d}" / f"mod{index // 50:03d}.py").write_text("changed\n", encoding="utf-8")
        write(repo, "untracked/new.py", "n\n")
        timed(f"synthetic {count} files, 100 edited + 1 untracked")
        os.utime(str(repo / "pkg01" / "mod001.py"), (1, 1))
        self.assertEqual((first, second), (second, rev))
        hub_started = time.perf_counter()
        hub = fingerprint.source(HUB)
        lines.append(f"hub tree ({len(hub.entries)} files): {time.perf_counter() - hub_started:.2f}s")
        report = "\n".join("  PERF " + line for line in lines)
        print("\n" + report, file=sys.stderr)
        target_file = os.environ.get("FINGERPRINT_PERF_REPORT")
        if target_file:
            Path(target_file).write_text(report + "\n", encoding="utf-8")


# ---------------------------------------------------------------- AC-12: evidence records

FP_A = {"overall": "sha256:" + "1" * 64, "roots": {".": "sha256:" + "1" * 64}}
D = lambda ch: "sha256:" + ch * 64  # noqa: E731


def claim_fields(**over: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {"kind": "review", "run_id": "run-1", "step_id": "review", "attempt": 1,
                            "base_revision": "b" * 40, "head_sha": "c" * 40, "scope": "working-tree",
                            "source_fingerprint": FP_A, "digests": {"plan": D("2"), "policy": D("3"), "commands": D("4"),
                                                                     "input": None, "test_def": None},
                            "result": {"status": "pass", "exit": None, "summary": {"findings": 0}}}
    base.update(over)
    return base


def current_state(**over: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {"source_fingerprint": {"overall": FP_A["overall"], "roots": dict(FP_A["roots"])},
                            "digests": {"plan": D("2"), "policy": D("3"), "commands": D("4")},
                            "head_sha": "c" * 40, "dirty": False}
    base.update(over)
    return base


class EvidenceTests(Case):
    def test_U_evidence_digest_01_a_record_is_written_once_synced_and_valid(self) -> None:
        run = self.tmp / "run"
        syncs: List[int] = []
        real_fsync = os.fsync
        with mock.patch.object(os, "fsync", side_effect=lambda fd: (syncs.append(fd), real_fsync(fd))[1]):
            record = evidence.write_claim(run, **claim_fields())
        self.assertGreaterEqual(len(syncs), 1, "the file is fsynced")
        path = run / "evidence" / f"{record['evidence_id']}.json"
        self.assertTrue(path.is_file())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), record)
        artifacts.validate_obj(record, "evidence")
        self.assertRegex(record["evidence_id"], r"^ev-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$")
        self.assertEqual((record["class"], record["enforcement"], record["legacy"], record["schema"]),
                         ("claim", "absent", False, "daedalus.evidence/1"))
        self.assertEqual(record["daedalus_version"], DAEDALUS_VERSION)
        self.assertRegex(record["ts"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
        # a Fingerprint object is stored as {overall, roots}
        repo = self.repo()
        found = fingerprint.source(repo, ["."])
        other = evidence.write_claim(run, **claim_fields(source_fingerprint=found))
        self.assertEqual(other["source_fingerprint"], {"overall": found.overall, "roots": found.roots})

    def test_U_evidence_digest_02_write_once(self) -> None:
        run = self.tmp / "run"
        with mock.patch.object(os, "urandom", return_value=b"\x01\x02\x03\x04"), \
                mock.patch.object(evidence, "_utc_now", return_value=1_700_000_000.0):
            first = evidence.write_claim(run, **claim_fields())
            path = run / "evidence" / f"{first['evidence_id']}.json"
            before = path.read_bytes()
            with self.assertRaises(ArtifactError) as caught:                         # every id attempt collides
                evidence.write_claim(run, **claim_fields(step_id="other"))
        self.assertEqual(caught.exception.code, "E_EVIDENCE_WRITE")
        self.assertEqual(path.read_bytes(), before, "an existing record is never replaced")
        self.assertEqual(len(list((run / "evidence").glob("*.json"))), 1)
        again = evidence.write_claim(run, **claim_fields(step_id="other"))            # a fresh id works
        self.assertNotEqual(again["evidence_id"], first["evidence_id"])

    def test_U_evidence_digest_03_the_class_is_not_settable(self) -> None:
        run = self.tmp / "run"
        for forbidden in ({"class": "ci"}, {"class": "local"}, {"evidence_id": "ev-20260101T000000Z-00000000"},
                          {"ts": "2000-01-01T00:00:00Z"}, {"daedalus_version": "9.9.9"}, {"schema": "daedalus.evidence/2"}):
            with self.subTest(forbidden):
                with self.assertRaises(ArtifactError) as caught:
                    evidence.write_claim(run, **claim_fields(**forbidden))
                self.assertEqual(caught.exception.code, "E_EVIDENCE_FIELD")
        with self.assertRaises(ArtifactError):                                       # unknown fields fail the schema
            evidence.write_claim(run, **claim_fields(prompt="the model's prompt text"))
        self.assertEqual(list((run / "evidence").glob("*.json")) if (run / "evidence").exists() else [], [])
        with mock.patch.dict(os.environ, {"DAEDALUS_EVIDENCE_CLASS": "ci", "CI": "true"}):   # no environment switch
            self.assertEqual(evidence.write_claim(run, **claim_fields())["class"], "claim")
        self.assertEqual(evidence.write_human(run, **claim_fields(kind="decision"))["class"], "human")
        self.assertEqual(sorted(r["class"] for r in evidence.load_all(run)), ["claim", "human"])
        self.assertFalse(hasattr(evidence, "write_ci"))

    def test_U_evidence_digest_04_freshness_lists_every_stale_digest(self) -> None:
        record = evidence.write_claim(self.tmp / "run", **claim_fields())
        self.assertEqual(evidence.freshness(record, current_state()), {"fresh": True, "stale_fields": []})
        self.assertEqual(evidence.freshness(record, {"overall": FP_A["overall"], "roots": FP_A["roots"], "plan": D("2"),
                                                     "policy": D("3"), "commands": D("4")}),
                         {"fresh": True, "stale_fields": []}, "the flat form works too")
        for name, change, stale in (
                ("root .", {"source_fingerprint": {"overall": D("9"), "roots": {".": D("9")}}}, ["source_fingerprint.roots.."]),
                ("plan", {"digests": {"plan": D("9"), "policy": D("3"), "commands": D("4")}}, ["digests.plan"]),
                ("policy", {"digests": {"plan": D("2"), "policy": D("9"), "commands": D("4")}}, ["digests.policy"]),
                ("commands", {"digests": {"plan": D("2"), "policy": D("3"), "commands": D("9")}}, ["digests.commands"]),
                ("missing", {"digests": {"plan": D("2"), "policy": D("3")}}, ["digests.commands"])):
            with self.subTest(name):
                self.assertEqual(evidence.freshness(record, current_state(**change)), {"fresh": False, "stale_fields": stale})
        many = evidence.freshness(record, current_state(digests={"plan": D("7"), "policy": D("8"), "commands": D("4")},
                                                        source_fingerprint={"overall": D("6"), "roots": {".": D("6")}}))
        self.assertEqual(many["stale_fields"], ["source_fingerprint.roots..", "digests.plan", "digests.policy"])
        null_ok = evidence.freshness(record, current_state())                          # input/test_def are null: not compared
        self.assertTrue(null_ok["fresh"])

    def test_U_evidence_digest_05_per_root_freshness(self) -> None:
        fp = {"overall": D("a"), "roots": {"web": D("b"), "api": D("c")}}
        record = evidence.write_claim(self.tmp / "run", **claim_fields(source_fingerprint=fp, digests={}))
        base = {"digests": {}, "head_sha": "c" * 40}
        same = dict(base, source_fingerprint={"overall": D("a"), "roots": {"web": D("b"), "api": D("c")}})
        self.assertTrue(evidence.freshness(record, same)["fresh"])
        other_root = dict(base, source_fingerprint={"overall": D("f"), "roots": {"web": D("b"), "api": D("c"), "docs": D("d")}})
        self.assertTrue(evidence.freshness(record, other_root)["fresh"], "a root the record doesn't name may change")
        web = dict(base, source_fingerprint={"overall": D("f"), "roots": {"web": D("9"), "api": D("c")}})
        self.assertEqual(evidence.freshness(record, web), {"fresh": False, "stale_fields": ["source_fingerprint.roots.web"]})
        gone = dict(base, source_fingerprint={"overall": D("a"), "roots": {"web": D("b")}})
        self.assertEqual(evidence.freshness(record, gone)["stale_fields"], ["source_fingerprint.roots.api"])
        both = dict(base, source_fingerprint={"overall": D("a"), "roots": {"web": D("1"), "api": D("2")}})
        self.assertEqual(evidence.freshness(record, both)["stale_fields"],
                         ["source_fingerprint.roots.api", "source_fingerprint.roots.web"])

    def test_U_evidence_digest_06_legacy_records_are_never_fresh(self) -> None:
        record = evidence.write_claim(self.tmp / "run", **claim_fields(legacy=True))
        self.assertEqual(evidence.freshness(record, current_state()), {"fresh": False, "stale_fields": ["legacy"]})
        older = dict(evidence.write_claim(self.tmp / "run2", **claim_fields()), legacy=True)
        self.assertFalse(evidence.freshness(older, current_state())["fresh"])

    def test_U_evidence_digest_07_a_head_scope_record_over_a_dirty_tree_is_stale(self) -> None:
        head = evidence.write_claim(self.tmp / "run", **claim_fields(scope="head"))
        self.assertTrue(evidence.freshness(head, current_state(dirty=False))["fresh"])
        self.assertEqual(evidence.freshness(head, current_state(dirty=True)), {"fresh": False, "stale_fields": ["scope"]})
        moved = evidence.freshness(head, current_state(head_sha="d" * 40))
        self.assertEqual(moved["stale_fields"], ["head_sha"])
        working = evidence.write_claim(self.tmp / "run", **claim_fields(scope="working-tree"))
        self.assertTrue(evidence.freshness(working, current_state(dirty=True, head_sha="d" * 40))["fresh"],
                        "a working-tree record is bound by its fingerprint, not by HEAD")
        fields = claim_fields(kind="test")
        del fields["scope"]                                                              # no scope: bound by digests only
        unscoped = evidence.write_claim(self.tmp / "run", **fields)
        self.assertTrue(evidence.freshness(unscoped, current_state(dirty=True))["fresh"])

    def test_U_evidence_digest_08_load_all(self) -> None:
        run = self.tmp / "run"
        self.assertEqual(evidence.load_all(run), [])
        with mock.patch.object(evidence, "_utc_now", side_effect=[1_700_000_002.0, 1_700_000_001.0, 1_700_000_003.0]):
            late = evidence.write_claim(run, **claim_fields(step_id="b"))
            early = evidence.write_human(run, **claim_fields(step_id="a", kind="decision"))
            last = evidence.write_claim(run, **claim_fields(step_id="c"))
        loaded = evidence.load_all(run)
        self.assertEqual([r["evidence_id"] for r in loaded], [early["evidence_id"], late["evidence_id"], last["evidence_id"]])
        (run / "evidence" / "notes.txt").write_text("ignored", encoding="utf-8")        # other files are ignored
        self.assertEqual(len(evidence.load_all(run)), 3)
        bad = run / "evidence" / "ev-20261201T000000Z-deadbeef.json"
        bad.write_text(json.dumps(dict(late, evidence_id="ev-20261201T000000Z-deadbeef", **{"class": "root"})), encoding="utf-8")
        with self.assertRaises(ArtifactError) as caught:
            evidence.load_all(run)
        self.assertEqual(caught.exception.code, "E_ARTIFACT_INVALID")
        bad.unlink()
        old = dict(late, schema="daedalus.evidence/2")                                   # newer than this Daedalus reads
        bad.write_text(json.dumps(old), encoding="utf-8")
        with self.assertRaises(ArtifactError) as caught:
            evidence.load_all(run)
        self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")


if __name__ == "__main__":
    if "--print-expected" in sys.argv[1:]:
        try:
            print(json.dumps(fixture_digests(build_fixture_repo(ROOT / "print-expected")), indent=2))
        finally:
            shutil.rmtree(str(ROOT), ignore_errors=True)
        sys.exit(0)
    verbosity = 2 if "-v" in sys.argv[1:] else 1
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=verbosity, exit=False).result
    finally:
        shutil.rmtree(str(ROOT), ignore_errors=True)
    sys.exit(0 if result.wasSuccessful() else 1)
PY
