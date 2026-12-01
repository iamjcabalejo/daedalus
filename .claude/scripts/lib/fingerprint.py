"""Reproducible source fingerprint (daedalus-hardening-p1b AC-11; plan §3.8, §3.11). Python 3.8+, stdlib only.

The fingerprint is a function of the files present in the working tree (PF-1: a deleted file contributes nothing,
whatever the index says), or of a revision's tree (`rev=`). Each entry is `(mode, blob, path)`; the overall digest is
sha256 over `mode\\0blob\\0path\\n` of every entry sorted by path bytes, and each root's digest uses the same entries
restricted to paths under that root (paths stay repo-relative).

Working-tree mode:
  1. candidates = tracked paths (index) + untracked, non-ignored paths; unmerged entries are E_FP_UNMERGED;
  2. the section 6.10 exclusions drop paths; so does a candidate that isn't a file or symlink in the working tree;
  3. mode from `lstat` (symlink 120000, executable 100755, regular 100644); a gitlink keeps 160000 and the index's
     commit (a dirty submodule isn't captured);
  4. blob: the index blob for an unchanged tracked file (`git diff-files`), `git hash-object --stdin-paths`
     (clean filters applied, as `git add` would) for everything else, the link text's blob for a symlink.
Git runs with GIT_OPTIONAL_LOCKS=0 and nothing here writes the index, refs or objects.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

from . import gitutil
from .artifacts import ArtifactError

E_FP_UNMERGED = "E_FP_UNMERGED"
E_FP_GIT = "E_FP_GIT"
E_FP_REV = "E_FP_REV"
E_FP_RACE = "E_FP_RACE"

# Roadmap section 6.10: generated records that describe the tree and so can't be part of it.
DEFAULT_EXCLUSIONS: Tuple[str, ...] = ("docs/reviews/**", "docs/qa/**", "docs/traces/**", "docs/scans/**",
                                       ".workflow/runs/**")
MODE_FILE, MODE_EXEC, MODE_LINK, MODE_GITLINK = "100644", "100755", "120000", "160000"
HASH_BATCH = 2000

Entry = Tuple[str, str, str]  # (mode, blob, path)


class Fingerprint(NamedTuple):
    overall: str  # sha256:<hex> over `mode\0blob\0path\n` of every entry, sorted by path bytes
    roots: Dict[str, str]  # root path -> digest of the entries under it
    entries: List[Any]  # sorted (mode, blob, path) entries


class FingerprintError(ArtifactError):
    """A fingerprint problem with a code and a fix (E_FP_UNMERGED, E_FP_GIT, E_FP_REV, E_FP_RACE)."""


# ---------- paths and exclusions ----------

def _path_bytes(path: str) -> bytes:
    return path.encode("utf-8", "surrogateescape")


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def _glob_regex(pattern: str) -> "re.Pattern[str]":
    """`**` matches anything (slashes included), `*` and `?` stay inside one path segment; the rest is literal.
    A pattern ending in `/**` also matches the folder itself."""
    out: List[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**", index):
            out.append(".*")
            index += 2
            if pattern.startswith("/", index) and out[-1] == ".*":
                out.append("/?")
                index += 1
        elif char == "*":
            out.append("[^/]*")
            index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(char))
            index += 1
    return re.compile("^" + "".join(out) + "$", re.DOTALL)


def _strip_dot(pattern: str) -> str:
    text = pattern.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _matcher(patterns: Iterable[str]) -> Any:
    compiled = [_glob_regex(_strip_dot(p)) for p in patterns if p and p.strip()]

    def excluded(path: str) -> bool:
        return any(regex.match(path) for regex in compiled)

    return excluded


def _norm_root(root: str) -> str:
    cleaned = root.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    return cleaned or "."


def _under(path: str, root: str) -> bool:
    return root == "." or path == root or path.startswith(root + "/")


# ---------- git plumbing ----------

def _git(top: Path, *args: str, input_bytes: Optional[bytes] = None) -> bytes:
    try:
        return gitutil.run_ex(top, *args, input_bytes=input_bytes, clean_env=True)
    except gitutil.GitError as err:
        raise FingerprintError(E_FP_GIT, err.message, "run it inside a git repository with a readable object store") from err


def _object_format(top: Path) -> str:
    try:
        out = gitutil.run_ex(top, "rev-parse", "--show-object-format", clean_env=True).decode().strip()
    except gitutil.GitError:
        return "sha1"
    return out if out in ("sha1", "sha256") else "sha1"


def _blob_id(data: bytes, algo: str) -> str:
    return hashlib.new(algo, b"blob %d\0" % len(data) + data).hexdigest()


def _hash_paths(top: Path, paths: List[str]) -> Dict[str, str]:
    """Blob ids of working-tree files with the repository's clean filters applied (as `git add` would). Paths that
    `--stdin-paths` can't carry (a newline or a leading quote) are hashed one by one with `--path`."""
    out: Dict[str, str] = {}
    plain = [p for p in paths if "\n" not in p and not p.startswith('"')]
    odd = [p for p in paths if p not in set(plain)]
    for start in range(0, len(plain), HASH_BATCH):
        chunk = plain[start:start + HASH_BATCH]
        data = ("\n".join(chunk) + "\n").encode("utf-8", "surrogateescape")
        try:
            raw = _git(top, "hash-object", "--stdin-paths", input_bytes=data)
        except FingerprintError as err:
            raise FingerprintError(E_FP_RACE, f"cannot hash the working tree ({err.message}); a file may have changed "
                                   "or vanished while fingerprinting", "retry once the tree is quiet") from err
        ids = raw.decode().split()
        if len(ids) != len(chunk):
            raise FingerprintError(E_FP_GIT, f"git hash-object returned {len(ids)} ids for {len(chunk)} paths",
                                   "retry; if it persists, report it")
        out.update(zip(chunk, ids))
    for path in odd:
        try:
            with open(os.path.join(str(top), path), "rb") as handle:
                data = handle.read()
            out[path] = _git(top, "hash-object", "--stdin", "--path=" + path, input_bytes=data).decode().strip()
        except OSError as err:
            raise FingerprintError(E_FP_RACE, f"cannot read {path}: {err.strerror or err}", "retry once the tree is quiet") from err
    return out


def _digest_entries(entries: Iterable[Entry]) -> str:
    hasher = hashlib.sha256()
    for mode, blob, path in entries:
        hasher.update(mode.encode() + b"\0" + blob.encode() + b"\0" + _path_bytes(path) + b"\n")
    return "sha256:" + hasher.hexdigest()


def _sorted(entries: Iterable[Entry]) -> List[Entry]:
    return sorted(entries, key=lambda e: _path_bytes(e[2]))


# ---------- the two modes ----------

def _worktree_entries(top: Path, excluded: Any, keep: Any = None) -> List[Entry]:
    staged = _git(top, "ls-files", "-s", "-v", "-z")
    tracked: Dict[str, Tuple[str, str, str]] = {}  # path -> (tag, mode, blob)
    unmerged: List[str] = []
    for record in gitutil.split_z(staged):
        head, _tab, raw_path = record.partition(b"\t")
        fields = head.split(b" ")
        if len(fields) != 4:
            raise FingerprintError(E_FP_GIT, f"unexpected `git ls-files -s -v` record {record[:80]!r}", "report this")
        tag, mode, blob, stage = (_decode(f) for f in fields)
        path = _decode(raw_path)
        if stage != "0":
            unmerged.append(path)
        else:
            tracked[path] = (tag, mode, blob)
    if unmerged:
        shown = ", ".join(sorted(set(unmerged))[:5])
        raise FingerprintError(E_FP_UNMERGED, f"{len(set(unmerged))} path(s) have unmerged index entries: {shown}",
                               "resolve the merge (or `git checkout -- <path>`), then fingerprint again")
    untracked = [_decode(p) for p in gitutil.split_z(_git(top, "ls-files", "-z", "--others", "--exclude-standard"))]
    changed = {_decode(p) for p in gitutil.split_z(_git(top, "diff-files", "--name-only", "-z"))}

    entries: List[Entry] = []
    to_hash: List[str] = []
    pending: Dict[str, Tuple[str, Optional[str]]] = {}  # path -> (mode, index blob or None)
    base = str(top)
    algo = _object_format(top)
    for path in list(tracked) + [p for p in untracked if p not in tracked]:
        if path.endswith("/") or excluded(path) or (keep is not None and not keep(path)):
            continue
        tag, index_mode, index_blob = tracked.get(path, ("?", "", ""))
        if index_mode == MODE_GITLINK:
            entries.append((MODE_GITLINK, index_blob, path))
            continue
        try:
            info = os.lstat(os.path.join(base, path))
        except OSError:
            continue  # PF-1: a path that isn't in the working tree contributes nothing, staged or not
        if stat.S_ISLNK(info.st_mode):
            try:
                text = os.fsencode(os.readlink(os.path.join(base, path)))
            except OSError:
                continue
            entries.append((MODE_LINK, _blob_id(text, algo), path))
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        mode = MODE_EXEC if info.st_mode & stat.S_IXUSR else MODE_FILE
        reusable = (path in tracked and tag == "H" and path not in changed
                    and index_mode in (MODE_FILE, MODE_EXEC))
        if reusable:
            entries.append((mode, index_blob, path))
        else:
            pending[path] = (mode, None)
            to_hash.append(path)
    if to_hash:
        blobs = _hash_paths(top, to_hash)
        entries += [(pending[path][0], blobs[path], path) for path in to_hash]
    return entries


def _rev_entries(top: Path, rev: str, excluded: Any) -> List[Entry]:
    try:
        gitutil.run_ex(top, "rev-parse", "--verify", "--quiet", rev + "^{tree}", clean_env=True)
    except gitutil.GitError as err:
        raise FingerprintError(E_FP_REV, f"{rev!r} isn't a revision with a tree", "pass a commit, tag or branch that exists") from err
    entries: List[Entry] = []
    for record in gitutil.split_z(_git(top, "ls-tree", "-r", "-z", rev)):
        head, _tab, raw_path = record.partition(b"\t")
        fields = head.split(b" ")
        if len(fields) != 3:
            raise FingerprintError(E_FP_GIT, f"unexpected `git ls-tree` record {record[:80]!r}", "report this")
        mode, kind, blob = (_decode(f) for f in fields)
        path = _decode(raw_path)
        if excluded(path):
            continue
        if kind == "commit":
            mode = MODE_GITLINK
        elif mode == MODE_LINK:
            pass
        else:
            mode = MODE_EXEC if int(mode, 8) & 0o111 else MODE_FILE
        entries.append((mode, blob, path))
    return entries


def source(repo: Union[str, Path], roots: Optional[Sequence[str]] = None, rev: Optional[str] = None,
           extra_exclusions: Iterable[str] = ()) -> Fingerprint:
    """The fingerprint of the working tree, or of `rev`. `extra_exclusions` are globs added to the section 6.10
    list for that call only; evidence always uses the default list. `roots` are repo-relative folders (default: just
    `.`); each gets its own digest."""
    top = _toplevel(repo)
    excluded = _matcher(list(DEFAULT_EXCLUSIONS) + list(extra_exclusions))
    entries = _sorted(_rev_entries(top, rev, excluded) if rev is not None else _worktree_entries(top, excluded))
    normalized = [_norm_root(r) for r in (roots or ["."])] or ["."]
    per_root: Dict[str, str] = {}
    for root in normalized:
        per_root[root] = _digest_entries(e for e in entries if _under(e[2], root))
    return Fingerprint(_digest_entries(entries), per_root, entries)


def _toplevel(repo: Union[str, Path]) -> Path:
    try:
        return gitutil.toplevel(repo)
    except gitutil.GitError as err:
        raise FingerprintError(E_FP_GIT, f"{repo} isn't inside a git repository: {err.message}",
                               "run it inside a git repository") from err


def diff_entries(a: Fingerprint, b: Fingerprint) -> Dict[str, List[str]]:
    """{added, modified, deleted} paths going from `a` to `b` (sorted)."""
    left = {path: (mode, blob) for mode, blob, path in a.entries}
    right = {path: (mode, blob) for mode, blob, path in b.entries}
    return {
        "added": sorted(p for p in right if p not in left),
        "modified": sorted(p for p in right if p in left and right[p] != left[p]),
        "deleted": sorted(p for p in left if p not in right),
    }


def paths_digest(repo: Union[str, Path], paths: Iterable[str]) -> str:
    """Digest of the named paths' working-tree entries (the test-definition digest). A name is a file, a folder
    (everything under it) or a glob; no section 6.10 exclusion applies, and a missing path contributes nothing."""
    top = _toplevel(repo)
    wanted = [_strip_dot(p) for p in paths if p and p.strip()]
    literal = [w.rstrip("/") for w in wanted if not any(c in w for c in "*?")]
    globs = [_glob_regex(w) for w in wanted if any(c in w for c in "*?")]

    def keep(path: str) -> bool:
        return (any(path == lit or path.startswith(lit + "/") for lit in literal)
                or any(g.match(path) for g in globs))

    return _digest_entries(_sorted(_worktree_entries(top, lambda _p: False, keep)))
