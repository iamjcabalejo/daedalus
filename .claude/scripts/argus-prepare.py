#!/usr/bin/env python3
"""Build Argus rubric.md and a per-file diff index for a review bundle.

Deterministic, standard library only, Python 3.8+. No network. Writes only under --bundle.

Usage:
  python3 -I argus-prepare.py --bundle DIR --checkout DIR --mode pr|local|scan --workspace DIR
      [--profile-packs a,b] [--stacks auto|a,b] [--extra-stacks a,b]
      [--domain NAME|none] [--house-rules p1,p2] [--ignore g1,g2]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
# Same convention as detect-stack.py: HUB is the .claude (or plugin) root that owns scripts/.
HUB = SCRIPT_DIR.parent


def load_detector():
    path = SCRIPT_DIR / "detect-stack.py"
    spec = importlib.util.spec_from_file_location("detect_stack_argus", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load detect-stack.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def csv_list(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [p.strip() for p in value.split(",") if p.strip()]


def die_usage(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 2


def die_io(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            rest = text[end + 4 :]
            return rest[1:] if rest.startswith("\n") else rest
    return text


def extract_section(text: str, heading: str) -> str:
    """Return the body of `## <heading>` through the next `## ` (fences ignored)."""
    lines = text.splitlines(keepends=True)
    start = None
    fence = None
    target = re.compile(r"^##\s+" + re.escape(heading) + r"\s*$")
    for i, line in enumerate(lines):
        if fence is None:
            m = re.match(r"^(```|~~~)", line)
            if m:
                fence = m.group(1)
                continue
            if target.match(line.rstrip("\n")):
                start = i
                break
        else:
            if line.startswith(fence):
                fence = None
    if start is None:
        return ""
    out = [lines[start]]
    fence = None
    for line in lines[start + 1 :]:
        if fence is None:
            m = re.match(r"^(```|~~~)", line)
            if m:
                fence = m.group(1)
                out.append(line)
                continue
            if re.match(r"^##\s+", line):
                break
            out.append(line)
        else:
            out.append(line)
            if line.startswith(fence):
                fence = None
    return "".join(out).rstrip() + "\n"


def drop_section(text: str, heading: str) -> str:
    """Remove a `## <heading>` section (through the next `## `), respecting fences."""
    lines = text.splitlines(keepends=True)
    start = None
    end = None
    fence = None
    target = re.compile(r"^##\s+" + re.escape(heading) + r"\s*$")
    for i, line in enumerate(lines):
        if fence is None:
            m = re.match(r"^(```|~~~)", line)
            if m:
                fence = m.group(1)
                continue
            if target.match(line.rstrip("\n")):
                start = i
                break
        else:
            if line.startswith(fence):
                fence = None
    if start is None:
        return text
    fence = None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if fence is None:
            m = re.match(r"^(```|~~~)", line)
            if m:
                fence = m.group(1)
                continue
            if re.match(r"^##\s+", line):
                end = j
                break
        else:
            if line.startswith(fence):
                fence = None
    return "".join(lines[:start] + lines[end:])


def skill_core(skill_text: str) -> str:
    body = strip_frontmatter(skill_text)
    # Drop Loading (any title that starts with "Loading").
    lines = body.splitlines(keepends=True)
    start = None
    fence = None
    for i, line in enumerate(lines):
        if fence is None:
            m = re.match(r"^(```|~~~)", line)
            if m:
                fence = m.group(1)
                continue
            if re.match(r"^##\s+Loading\b", line):
                start = i
                break
        else:
            if line.startswith(fence):
                fence = None
    if start is not None:
        fence = None
        end = len(lines)
        for j in range(start + 1, len(lines)):
            line = lines[j]
            if fence is None:
                m = re.match(r"^(```|~~~)", line)
                if m:
                    fence = m.group(1)
                    continue
                if re.match(r"^##\s+", line):
                    end = j
                    break
            else:
                if line.startswith(fence):
                    fence = None
        body = "".join(lines[:start] + lines[end:])
    return body.rstrip() + "\n"


def path_ignored(path: str, ignore_globs: Sequence[str], detector) -> bool:
    if not ignore_globs:
        return False
    idx = detector.index_files([path])
    return detector.matches_any(idx, list(ignore_globs))


def unquote_git_path(raw: str) -> str:
    """Undo git's C-style quoted path (\"a b\", \"a\\t\", or UTF-8 octal escapes)."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            # Git emits UTF-8 as octal escapes (\303\251 → é). unicode_escape
            # yields Latin-1 codepoints; round-trip latin-1 → utf-8 recovers them.
            return (
                bytes(text[1:-1], "utf-8")
                .decode("unicode_escape")
                .encode("latin-1")
                .decode("utf-8")
            )
        except Exception:
            # Fallback: strip quotes and common escapes.
            inner = text[1:-1]
            return (
                inner.replace("\\\\", "\\")
                .replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace('\\"', '"')
            )
    return text


def split_diff(diff_text: str) -> List[str]:
    """Split a unified diff into per-file patches at each `diff --git ` line; preserve bytes."""
    if not diff_text:
        return []
    # Keep leading content before the first diff --git (usually empty).
    parts: List[str] = []
    starts = [m.start() for m in re.finditer(r"(?m)^diff --git ", diff_text)]
    if not starts:
        return [diff_text] if diff_text else []
    if starts[0] > 0:
        # Unusual preamble: attach to the first file patch so concat still round-trips.
        first = diff_text[: starts[1]] if len(starts) > 1 else diff_text
        # Rebuild properly:
        chunks = []
        for i, start in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(diff_text)
            chunks.append(diff_text[start:end])
        if starts[0] > 0:
            chunks[0] = diff_text[: starts[0]] + chunks[0]
        return chunks
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(diff_text)
        parts.append(diff_text[start:end])
    return parts


def parse_file_patch(patch: str) -> Dict[str, Any]:
    status = "M"
    binary = False
    path = ""
    old_path = ""
    new_path = ""
    lines = patch.splitlines()
    for line in lines:
        if line.startswith("new file mode"):
            status = "A"
        elif line.startswith("deleted file mode"):
            status = "D"
        elif line.startswith("rename from"):
            status = "R"
            old_path = unquote_git_path(line[len("rename from") :].strip())
        elif line.startswith("rename to"):
            new_path = unquote_git_path(line[len("rename to") :].strip())
        elif line.startswith("Binary files ") and " differ" in line:
            binary = True
        elif line.startswith("+++ "):
            rest = unquote_git_path(line[4:].strip())
            if rest == "/dev/null":
                pass
            elif rest.startswith("b/"):
                new_path = rest[2:]
            else:
                new_path = rest
        elif line.startswith("--- "):
            rest = unquote_git_path(line[4:].strip())
            if rest == "/dev/null":
                pass
            elif rest.startswith("a/"):
                old_path = rest[2:]
            else:
                old_path = rest
        elif line.startswith("diff --git "):
            # diff --git a/foo b/bar  (paths may be C-quoted when they contain spaces)
            m = re.match(r"^diff --git\s+(?P<a>.+)\s+(?P<b>.+)$", line)
            if m:
                a = unquote_git_path(m.group("a"))
                b = unquote_git_path(m.group("b"))
                if a.startswith("a/"):
                    a = a[2:]
                if b.startswith("b/"):
                    b = b[2:]
                old_path = old_path or a
                new_path = new_path or b
    if status == "D":
        path = old_path or new_path
    else:
        path = new_path or old_path
    added = deleted = 0
    if not binary:
        for line in lines:
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                deleted += 1
    return {
        "path": path,
        "status": status,
        "binary": binary,
        "added": added,
        "deleted": deleted,
        "patch_lines": patch.count("\n") + (0 if patch.endswith("\n") or not patch else 1),
        "old_path": old_path,
        "new_path": new_path,
    }


def head_lines_for(checkout: Path, path: str, status: str, binary: bool) -> str:
    if binary:
        return "-"
    if status == "D":
        return "0"
    target = checkout / path
    try:
        with open(target, "rb") as fh:
            data = fh.read()
        if b"\0" in data:
            return "-"
        return str(data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1))
    except OSError:
        return "0"


def added_lines_text(diff_text: str, ignored_paths: Set[str]) -> str:
    """Concatenate added lines from non-ignored file patches (for signal detection)."""
    chunks = []
    for patch in split_diff(diff_text):
        info = parse_file_patch(patch)
        if info["path"] in ignored_paths or info["binary"]:
            continue
        for line in patch.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                chunks.append(line[1:])
    return "\n".join(chunks)


def root_manifests(checkout: Path, detector) -> List[str]:
    fixed: List[str] = []
    try:
        for entry in sorted(checkout.iterdir()):
            if entry.is_file():
                rel = entry.name
                if detector.is_manifest(rel) or detector.is_primary(rel):
                    fixed.append(rel)
        gh = checkout / ".github" / "workflows"
        if gh.is_dir():
            for f in sorted(gh.iterdir()):
                if f.is_file() and f.suffix in (".yml", ".yaml"):
                    fixed.append(".github/workflows/" + f.name)
        return fixed
    except OSError:
        return []


def covering_packs(path: str, selected: Sequence[str], packs: Dict[str, Any], detector) -> List[str]:
    idx = detector.index_files([path])
    hit = []
    for name in selected:
        spec = packs.get(name) or {"files": [], "weak": [], "signals": []}
        patterns = list(spec.get("files") or []) + list(spec.get("weak") or [])
        if patterns and detector.matches_any(idx, patterns):
            hit.append(name)
    return hit


def resolve_domain(
    domain: str, workspace: Path, home: Path, root: Path
) -> Tuple[str, Optional[Path], str]:
    """Return (status, path_or_None, header_token). status: none|missing|loaded."""
    if not domain or domain == "none":
        return "none", None, "none"
    candidates: List[Tuple[str, Path]] = []
    for label, base in (("<workspace>", workspace / ".claude"), ("~", home / ".claude"), ("<root>", root)):
        for skill in ("argus-rubric", "argus"):
            candidates.append((label, base / "skills" / skill / "domains" / (domain + ".md")))
    for label, path in candidates:
        if path.is_file():
            if label == "~":
                # Path under home: show ~/… relative to home's .claude parent? Plan: ~/…
                try:
                    rel = path.relative_to(home)
                    shown = "~/" + str(rel).replace(os.sep, "/")
                except ValueError:
                    shown = "~/.claude/skills/argus-rubric/domains/" + domain + ".md"
            elif label == "<workspace>":
                try:
                    rel = path.relative_to(workspace)
                    shown = "<workspace>/" + str(rel).replace(os.sep, "/")
                except ValueError:
                    shown = "<workspace>/.claude/skills/argus-rubric/domains/" + domain + ".md"
            else:
                try:
                    rel = path.relative_to(root)
                    shown = "<root>/" + str(rel).replace(os.sep, "/")
                except ValueError:
                    shown = "<root>/skills/argus-rubric/domains/" + domain + ".md"
            return "loaded", path, "loaded:" + shown
    return "missing", None, "missing"


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def build_rubric(
    mode: str,
    selected: List[str],
    uncovered: List[str],
    domain_header: str,
    missing_house: List[str],
    skill_body: str,
    failure_modes: str,
    pack_reviews: List[Tuple[str, str]],
    generic_review: Optional[str],
    domain_body: Optional[str],
    domain_part_path: str,
    house_parts: List[Tuple[str, str]],
    template_body: str,
    template_part: str,
    scan_md: Optional[str],
    pack_entries: List[Tuple[str, str]],
) -> str:
    packs_csv = ",".join(selected)
    uncovered_csv = ",".join(uncovered)
    missing_csv = ",".join(missing_house)
    header = (
        "<!-- argus-rubric mode={mode} packs={packs} uncovered={uncovered} "
        "domain={domain} missing_house_rules={missing} -->\n"
    ).format(mode=mode, packs=packs_csv, uncovered=uncovered_csv, domain=domain_header, missing=missing_csv)

    parts: List[str] = [header]
    parts.append("<!-- rubric-part: skills/argus-rubric/SKILL.md -->\n")
    parts.append(skill_body if skill_body.endswith("\n") else skill_body + "\n")

    if mode == "scan" and scan_md is not None:
        parts.append("<!-- rubric-part: skills/argus-rubric/scan.md -->\n")
        parts.append(scan_md if scan_md.endswith("\n") else scan_md + "\n")

    parts.append("<!-- rubric-part: skills/stacks/failure-modes.md -->\n")
    parts.append(failure_modes if failure_modes.endswith("\n") else failure_modes + "\n")

    for name, body in pack_reviews:
        parts.append("<!-- rubric-part: skills/stacks/{name}.md#Review -->\n".format(name=name))
        parts.append(body if body.endswith("\n") else body + "\n")
        if mode == "scan":
            # Entry points accompany each pack when present.
            for ename, ebody in pack_entries:
                if ename == name and ebody.strip():
                    parts.append(
                        "<!-- rubric-part: skills/stacks/{name}.md#Entry points (scan mode) -->\n".format(
                            name=name
                        )
                    )
                    parts.append(ebody if ebody.endswith("\n") else ebody + "\n")

    if generic_review is not None:
        parts.append("<!-- rubric-part: skills/stacks/_generic.md#Review -->\n")
        parts.append(generic_review if generic_review.endswith("\n") else generic_review + "\n")

    if domain_body is not None:
        parts.append("<!-- rubric-part: {p} -->\n".format(p=domain_part_path))
        parts.append(domain_body if domain_body.endswith("\n") else domain_body + "\n")

    for rel, body in house_parts:
        parts.append("<!-- rubric-part: {rel} -->\n".format(rel=rel))
        parts.append(body if body.endswith("\n") else body + "\n")

    parts.append("<!-- rubric-part: {t} -->\n".format(t=template_part))
    parts.append(template_body if template_body.endswith("\n") else template_body + "\n")
    return "".join(parts)


def run(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build Argus rubric and diff index")
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--mode", required=True, choices=("pr", "local", "scan"))
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--profile-packs", default="")
    parser.add_argument("--stacks", default="auto")
    parser.add_argument("--extra-stacks", default="")
    parser.add_argument("--domain", default="none")
    parser.add_argument("--house-rules", default="")
    parser.add_argument("--ignore", default="")
    args = parser.parse_args(argv)

    bundle = Path(args.bundle)
    checkout = Path(args.checkout)
    workspace = Path(args.workspace)
    if not bundle.is_dir():
        return die_usage("--bundle must be an existing directory")
    if not checkout.is_dir():
        return die_usage("--checkout must be an existing directory")
    if not workspace.is_dir():
        return die_usage("--workspace must be an existing directory")

    try:
        detector = load_detector()
    except Exception as err:
        return die_io("failed to import detect-stack.py: {0}".format(err))

    warnings: List[str] = []
    ignore = csv_list(args.ignore)
    profile_packs = csv_list(args.profile_packs)
    extra = csv_list(args.extra_stacks)
    house_rules = csv_list(args.house_rules)
    domain_name = args.domain.strip() or "none"

    packs = detector.load_packs()
    known = set(packs.keys())

    # Changed files from pr.json (scan may have an empty list).
    pr_path = bundle / "pr.json"
    changed: List[str] = []
    if pr_path.is_file():
        try:
            pr = json.loads(pr_path.read_text(encoding="utf-8"))
            files = pr.get("files") or []
            for entry in files:
                if isinstance(entry, dict) and entry.get("path"):
                    changed.append(str(entry["path"]))
                elif isinstance(entry, str):
                    changed.append(entry)
        except (OSError, ValueError) as err:
            return die_io("cannot read pr.json: {0}".format(err))

    ignored_paths = {p for p in changed if path_ignored(p, ignore, detector)}
    changed_effective = [p for p in changed if p not in ignored_paths]

    # Pack selection
    selected: List[str] = []
    stacks_arg = args.stacks.strip()
    if args.mode == "scan" or (stacks_arg and stacks_arg != "auto"):
        # Explicit list (scan always passes --stacks).
        if stacks_arg and stacks_arg != "auto":
            for name in csv_list(stacks_arg):
                if name not in known:
                    warnings.append("WARNING unknown pack skipped: {0}".format(name))
                elif name not in selected:
                    selected.append(name)
        else:
            # scan with auto: treat profile packs as the list
            for name in profile_packs:
                if name in known and name not in selected:
                    selected.append(name)
    else:
        manifests = root_manifests(checkout, detector)
        idx = detector.index_files(changed_effective + manifests)
        diff_path = bundle / "diff.patch"
        try:
            diff_text = diff_path.read_text(encoding="utf-8") if diff_path.is_file() else ""
        except OSError as err:
            return die_io("cannot read diff.patch: {0}".format(err))
        signal_text = added_lines_text(diff_text, ignored_paths)
        selected_set: Set[str] = set()
        for name in profile_packs:
            if name in known:
                selected_set.add(name)
            elif name:
                warnings.append("WARNING unknown pack skipped: {0}".format(name))
        for name, spec in sorted(packs.items()):
            strong = detector.matches_any(idx, spec.get("files") or []) or any(
                detector.signal_found(s, signal_text) for s in (spec.get("signals") or [])
            )
            if strong:
                selected_set.add(name)
        selected = sorted(selected_set)

    for name in extra:
        if name not in known:
            warnings.append("WARNING unknown pack skipped: {0}".format(name))
        elif name not in selected:
            selected.append(name)
    selected = sorted(set(selected))

    # Coverage / uncovered (pr/local). Scan always includes _generic Review.
    uncovered: List[str] = []
    if args.mode != "scan":
        for path in changed_effective:
            covers = covering_packs(path, selected, packs, detector)
            if not covers:
                uncovered.append(path)
        uncovered = sorted(uncovered)

    # Domain
    home = Path.home()
    domain_status, domain_path, domain_header = resolve_domain(domain_name, workspace, home, HUB)
    domain_body = None
    domain_part = ""
    if domain_status == "loaded" and domain_path is not None:
        try:
            domain_body = read_text(domain_path)
        except OSError as err:
            return die_io("cannot read domain pack: {0}".format(err))
        # Part marker uses the display path without the loaded: prefix's scheme — use skills/… when under root,
        # otherwise the header-style path.
        if domain_header.startswith("loaded:"):
            shown = domain_header[len("loaded:") :]
            if shown.startswith("<root>/"):
                domain_part = shown[len("<root>/") :]
            elif shown.startswith("<workspace>/"):
                domain_part = shown  # keep tokenized path
            elif shown.startswith("~/"):
                domain_part = shown
            else:
                domain_part = shown
        else:
            domain_part = "skills/argus-rubric/domains/{0}.md".format(domain_name)

    # House rules
    house_parts: List[Tuple[str, str]] = []
    missing_house: List[str] = []
    for rel in house_rules:
        hp = checkout / rel
        if hp.is_file():
            try:
                house_parts.append((rel, read_text(hp)))
            except OSError as err:
                return die_io("cannot read house rule {0}: {1}".format(rel, err))
        else:
            missing_house.append(rel)

    # Skill / packs / templates from HUB
    skill_path = HUB / "skills" / "argus-rubric" / "SKILL.md"
    fm_path = HUB / "skills" / "stacks" / "failure-modes.md"
    generic_path = HUB / "skills" / "stacks" / "_generic.md"
    scan_path = HUB / "skills" / "argus-rubric" / "scan.md"
    try:
        skill_body = skill_core(read_text(skill_path))
        failure_modes = read_text(fm_path)
    except OSError as err:
        return die_io("cannot read skill or failure-modes: {0}".format(err))

    pack_reviews: List[Tuple[str, str]] = []
    pack_entries: List[Tuple[str, str]] = []
    for name in selected:
        p = HUB / "skills" / "stacks" / (name + ".md")
        if not p.is_file():
            warnings.append("WARNING pack file missing: {0}".format(name))
            continue
        try:
            text = read_text(p)
        except OSError as err:
            return die_io("cannot read pack {0}: {1}".format(name, err))
        review = extract_section(text, "Review")
        if review.strip():
            pack_reviews.append((name, review))
        if args.mode == "scan":
            entry = extract_section(text, "Entry points (scan mode)")
            pack_entries.append((name, entry))

    generic_review = None
    need_generic = args.mode == "scan" or bool(uncovered)
    if need_generic:
        try:
            generic_review = extract_section(read_text(generic_path), "Review")
        except OSError as err:
            return die_io("cannot read _generic.md: {0}".format(err))

    scan_md = None
    if args.mode == "scan":
        try:
            scan_md = read_text(scan_path)
        except OSError as err:
            return die_io("cannot read scan.md: {0}".format(err))
        template_part = "skills/argus-rubric/scan-template.md"
        template_path = HUB / "skills" / "argus-rubric" / "scan-template.md"
    else:
        template_part = "skills/argus-rubric/review-template.md"
        template_path = HUB / "skills" / "argus-rubric" / "review-template.md"
    try:
        template_body = read_text(template_path)
    except OSError as err:
        return die_io("cannot read template: {0}".format(err))

    rubric = build_rubric(
        mode=args.mode,
        selected=selected,
        uncovered=uncovered if args.mode != "scan" else [],
        domain_header=domain_header,
        missing_house=missing_house,
        skill_body=skill_body,
        failure_modes=failure_modes,
        pack_reviews=pack_reviews,
        generic_review=generic_review,
        domain_body=domain_body,
        domain_part_path=domain_part or "skills/argus-rubric/domains/{0}.md".format(domain_name),
        house_parts=house_parts,
        template_body=template_body,
        template_part=template_part,
        scan_md=scan_md,
        pack_entries=pack_entries,
    )

    rubric_path = bundle / "rubric.md"
    try:
        rubric_path.write_text(rubric, encoding="utf-8")
    except OSError as err:
        return die_io("cannot write rubric.md: {0}".format(err))

    diff_index_path = ""
    if args.mode in ("pr", "local"):
        diff_path = bundle / "diff.patch"
        try:
            diff_text = diff_path.read_text(encoding="utf-8") if diff_path.is_file() else ""
        except OSError as err:
            return die_io("cannot read diff.patch: {0}".format(err))
        diff_dir = bundle / "diff"
        try:
            if diff_dir.exists():
                for child in diff_dir.iterdir():
                    if child.is_file():
                        child.unlink()
            else:
                diff_dir.mkdir(parents=True, exist_ok=True)
        except OSError as err:
            return die_io("cannot prepare diff/: {0}".format(err))

        patches = split_diff(diff_text)
        index_lines = ["n\tpath\tstatus\tadded\tdeleted\tpatch_lines\thead_lines\tpacks\tignored"]
        for i, patch in enumerate(patches, start=1):
            info = parse_file_patch(patch)
            path = info["path"] or "unknown"
            ignored = "1" if path in ignored_paths or path_ignored(path, ignore, detector) else "0"
            covers = covering_packs(path, selected, packs, detector)
            packs_cell = ",".join(covers) if covers else "-"
            head = head_lines_for(checkout, path, info["status"], info["binary"])
            # Preserve exact patch bytes (including whether it ends with newline).
            out_name = "{0:04d}.patch".format(i)
            try:
                (diff_dir / out_name).write_bytes(patch.encode("utf-8"))
            except OSError as err:
                return die_io("cannot write {0}: {1}".format(out_name, err))
            # patch_lines: count of lines in the patch file as written
            patch_line_count = patch.count("\n") + (0 if patch.endswith("\n") or patch == "" else 1)
            index_lines.append(
                "{n}\t{path}\t{status}\t{added}\t{deleted}\t{pl}\t{hl}\t{packs}\t{ign}".format(
                    n="{0:04d}".format(i),
                    path=path,
                    status="binary" if info["binary"] else info["status"],
                    added=info["added"],
                    deleted=info["deleted"],
                    pl=patch_line_count,
                    hl=head,
                    packs=packs_cell,
                    ign=ignored,
                )
            )
        # Round-trip check is the caller's; we write the index.
        index_path = bundle / "diff-index.tsv"
        try:
            index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
        except OSError as err:
            return die_io("cannot write diff-index.tsv: {0}".format(err))
        diff_index_path = str(index_path)

    # KEY=value output
    def emit(key: str, value: str) -> None:
        print("{0}={1}".format(key, value))

    for w in warnings:
        print(w)
    emit("RUBRIC", str(rubric_path))
    emit("RUBRIC_CHARS", str(len(rubric)))
    emit("PACKS", ",".join(selected))
    emit("UNCOVERED", ",".join(uncovered))
    emit("DOMAIN", domain_status)
    emit("DOMAIN_PATH", domain_header if domain_status != "loaded" else domain_header[len("loaded:") :])
    emit("MISSING", ",".join(missing_house))
    if diff_index_path:
        emit("DIFF_INDEX", diff_index_path)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    try:
        return run(argv)
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
