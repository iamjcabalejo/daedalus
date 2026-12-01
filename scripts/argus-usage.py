#!/usr/bin/env python3
"""Report token and read stats for Argus subagent transcripts (hub-only; not shipped).

Finds runs whose `.meta.json` `agentType` ends with `argus`. Prints paths and counts only:
never tool-result text, and only the program name of a Bash command.

Usage:
  python3 -I scripts/argus-usage.py [--projects DIR]... [--since ISO] [--until ISO]
                                    [--project SUBSTR] [--json]

Python 3.8+, standard library only. No network.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

BYTES_PER_TOKEN = 4  # approximate; labeled as such in output


def parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_ts(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        try:
            return parse_iso(value)
        except ValueError:
            return None
    return None


def approx_tokens(text: str) -> int:
    return max(0, (len(text.encode("utf-8")) + BYTES_PER_TOKEN - 1) // BYTES_PER_TOKEN)


def bash_program(command: str) -> str:
    text = (command or "").strip()
    if not text:
        return ""
    # Drop env assignments and common wrappers; keep the first real program name only.
    parts = text.replace("\\\n", " ").split()
    i = 0
    while i < len(parts):
        part = parts[i]
        if "=" in part and not part.startswith("-") and not part.startswith("./") and "/" not in part.split("=", 1)[0]:
            i += 1
            continue
        if part in ("command", "env", "nice", "nohup", "sudo", "time"):
            i += 1
            continue
        name = Path(part).name
        return name or part
    return ""


def is_rubric_path(path: str) -> bool:
    p = path.replace("\\", "/")
    markers = (
        "/skills/argus-rubric/",
        "/skills/argus/",
        "/skills/stacks/",
        "/domains/",
        "/rubric.md",
    )
    if p.endswith("rubric.md") or p.endswith("/rubric.md"):
        return True
    return any(m in p for m in markers)


def is_bundle_path(path: str, bundle_hints: Iterable[str]) -> bool:
    p = path.replace("\\", "/")
    if "/bundle" in p or p.endswith("/diff.patch") or p.endswith("/pr.json") or "/diff/" in p:
        # Prefer explicit bundle folder when known; otherwise heuristics.
        for hint in bundle_hints:
            if hint and hint in p:
                return True
        if re.search(r"/argus[^/]*/|/\.argus/|/bundle/", p):
            return True
        if p.endswith(("diff.patch", "pr.json", "diff-index.tsv", "ticket.md", "prior.md", "replies.md", "bundle.json")):
            return True
    return False


def line_range(offset: Any, limit: Any) -> Tuple[int, int]:
    """Inclusive 1-based range. A Read with no offset covers the whole file as (1, 10**9)."""
    if offset is None and limit is None:
        return (1, 10**9)
    start = int(offset) if offset is not None else 1
    if limit is None:
        end = 10**9
    else:
        end = start + int(limit) - 1
    return (start, end)


def ranges_overlap(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    return not (a[1] < b[0] or b[1] < a[0])


def usage_input(u: Dict[str, Any]) -> int:
    return int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(
        u.get("cache_creation_input_tokens") or 0
    )


def usage_output(u: Dict[str, Any]) -> int:
    return int(u.get("output_tokens") or 0)


def context_size(u: Dict[str, Any]) -> int:
    return usage_input(u)


def find_meta_files(projects_dirs: List[Path]) -> List[Path]:
    found: List[Path] = []
    for root in projects_dirs:
        if not root.is_dir():
            continue
        for meta in root.rglob("*.meta.json"):
            # Prefer subagents/; still accept any *.meta.json under the projects tree.
            found.append(meta)
    return found


def load_run(meta_path: Path) -> Optional[Dict[str, Any]]:
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    agent_type = str(meta.get("agentType") or "")
    if not agent_type.endswith("argus"):
        return None
    jsonl = Path(str(meta_path)[: -len(".meta.json")] + ".jsonl")
    if not jsonl.is_file():
        return None
    return {"meta": meta, "meta_path": meta_path, "jsonl": jsonl, "agent_type": agent_type}


def iter_events(jsonl: Path) -> Iterable[Dict[str, Any]]:
    try:
        with jsonl.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def analyze_run(run: Dict[str, Any]) -> Dict[str, Any]:
    events = list(iter_events(run["jsonl"]))
    first_ts = None
    for ev in events:
        first_ts = parse_ts(ev.get("timestamp"))
        if first_ts is not None:
            break

    turns: List[Dict[str, Any]] = []
    tool_by_id: Dict[str, Dict[str, Any]] = {}
    bucket_bytes = {"rubric": 0, "bundle": 0, "code_read": 0, "search": 0, "shell": 0}
    rubric_source_reads = 0
    rubric_md_reads = 0
    read_history: List[Tuple[str, Tuple[int, int]]] = []  # (path, range)
    reread_ranges = 0
    bundle_hints: List[str] = []

    # Collect tool uses first to know bundle paths from brief/cwd if present.
    for ev in events:
        cwd = ev.get("cwd")
        if isinstance(cwd, str) and cwd:
            bundle_hints.append(cwd)

    for ev in events:
        et = ev.get("type")
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}

        if et == "assistant":
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
            if usage:
                turns.append({"usage": usage, "timestamp": ev.get("timestamp")})
            content = msg.get("content") or []
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                tid = block.get("id") or ""
                name = block.get("name") or ""
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                tool_by_id[tid] = {"name": name, "input": inp}
                if name == "Read":
                    path = str(inp.get("file_path") or inp.get("path") or "")
                    rng = line_range(inp.get("offset"), inp.get("limit"))
                    if path.endswith("rubric.md") or path.replace("\\", "/").endswith("/rubric.md"):
                        rubric_md_reads += 1
                    elif is_rubric_path(path):
                        rubric_source_reads += 1
                    for prev_path, prev_rng in read_history:
                        if prev_path == path and ranges_overlap(prev_rng, rng):
                            reread_ranges += 1
                            break
                    read_history.append((path, rng))
                elif name == "Bash":
                    # Only keep the program name for later reporting; never the full command.
                    tool_by_id[tid]["program"] = bash_program(str(inp.get("command") or ""))

        elif et == "user":
            content = msg.get("content") or []
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tid = str(block.get("tool_use_id") or "")
                tool = tool_by_id.get(tid) or {}
                name = tool.get("name") or ""
                raw = block.get("content")
                if isinstance(raw, list):
                    text = "".join(
                        str(part.get("text") if isinstance(part, dict) else part) for part in raw
                    )
                else:
                    text = "" if raw is None else str(raw)
                nbytes = len(text.encode("utf-8"))
                inp = tool.get("input") or {}
                if name == "Read":
                    path = str(inp.get("file_path") or inp.get("path") or "")
                    if is_rubric_path(path):
                        bucket_bytes["rubric"] += nbytes
                    elif is_bundle_path(path, bundle_hints):
                        bucket_bytes["bundle"] += nbytes
                    else:
                        bucket_bytes["code_read"] += nbytes
                elif name in ("Grep", "Glob"):
                    bucket_bytes["search"] += nbytes
                elif name == "Bash":
                    bucket_bytes["shell"] += nbytes
                else:
                    # Other tools: ignore for buckets.
                    pass

    summed_in = sum(usage_input(t["usage"]) for t in turns)
    summed_out = sum(usage_output(t["usage"]) for t in turns)
    first_ctx = context_size(turns[0]["usage"]) if turns else 0
    final_ctx = context_size(turns[-1]["usage"]) if turns else 0
    run_id = run["jsonl"].stem
    if run_id.startswith("agent-"):
        run_id = run_id[len("agent-") :]
    # Short id: first 8 hex chars when present.
    short = run_id[:8]

    return {
        "id": short,
        "run_id": run_id,
        "agent_type": run["agent_type"],
        "first_event": first_ts.isoformat().replace("+00:00", "Z") if first_ts else None,
        "turns": len(turns),
        "first_turn_context": first_ctx,
        "final_context": final_ctx,
        "summed_input": summed_in,
        "summed_output": summed_out,
        "approx_tool_result_tokens": {k: (v + BYTES_PER_TOKEN - 1) // BYTES_PER_TOKEN for k, v in bucket_bytes.items()},
        "rubric_source_reads": rubric_source_reads,
        "rubric_md_reads": rubric_md_reads,
        "reread_ranges": reread_ranges,
        "meta_path": str(run["meta_path"]),
        "jsonl_path": str(run["jsonl"]),
        "project": str(run["meta_path"].relative_to(run["meta_path"].parents[len(run["meta_path"].parts) - 1]))
        if False
        else _project_label(run["meta_path"]),
    }


def _project_label(meta_path: Path) -> str:
    # …/projects/<project-id>/…/subagents/agent-….meta.json
    parts = meta_path.parts
    try:
        idx = parts.index("projects")
        return parts[idx + 1] if idx + 1 < len(parts) else str(meta_path)
    except ValueError:
        return str(meta_path)


def filter_runs(
    runs: List[Dict[str, Any]],
    since: Optional[datetime],
    until: Optional[datetime],
    project_substr: Optional[str],
) -> List[Dict[str, Any]]:
    out = []
    for run in runs:
        if project_substr and project_substr not in run.get("project", "") and project_substr not in run.get(
            "meta_path", ""
        ):
            continue
        ts = parse_ts(run.get("first_event")) if isinstance(run.get("first_event"), str) else None
        # Re-parse from the stored ISO.
        if run.get("first_event"):
            try:
                ts = parse_iso(run["first_event"].replace("Z", "+00:00") if run["first_event"].endswith("Z") else run["first_event"])
            except ValueError:
                ts = None
        if since and (ts is None or ts < since):
            continue
        if until and (ts is None or ts > until):
            continue
        out.append(run)
    return out


def print_text(runs: List[Dict[str, Any]]) -> None:
    print(
        "id\tturns\tfirst_ctx\tfinal_ctx\tsummed_in\tsummed_out\trubric_src\trubric_md\trereads\t"
        "approx_rubric\tapprox_bundle\tapprox_code\tapprox_search\tapprox_shell\tagent"
    )
    for r in runs:
        approx = r["approx_tool_result_tokens"]
        print(
            "{id}\t{turns}\t{first_turn_context}\t{final_context}\t{summed_input}\t{summed_output}\t"
            "{rubric_source_reads}\t{rubric_md_reads}\t{reread_ranges}\t"
            "{ar}\t{ab}\t{ac}\t{as_}\t{ash}\t{agent_type}".format(
                ar=approx.get("rubric", 0),
                ab=approx.get("bundle", 0),
                ac=approx.get("code_read", 0),
                as_=approx.get("search", 0),
                ash=approx.get("shell", 0),
                **r,
            )
        )
    print(
        "# approx_tool_result_tokens are byte-based estimates ({} bytes/token); never tool-result text".format(
            BYTES_PER_TOKEN
        ),
        file=sys.stderr,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Argus subagent usage report (hub-only)")
    parser.add_argument(
        "--projects",
        action="append",
        default=[],
        help="Claude projects folder (repeatable). Default: ~/.claude/projects",
    )
    parser.add_argument("--since", default=None, help="Include runs with first event >= this ISO timestamp")
    parser.add_argument("--until", default=None, help="Include runs with first event <= this ISO timestamp")
    parser.add_argument("--project", default=None, help="Substring filter on the project path id")
    parser.add_argument("--json", action="store_true", help="Emit JSON array")
    args = parser.parse_args(argv)

    projects = [Path(p).expanduser() for p in args.projects] if args.projects else [
        Path.home() / ".claude" / "projects"
    ]
    since = parse_iso(args.since) if args.since else None
    until = parse_iso(args.until) if args.until else None

    analyzed: List[Dict[str, Any]] = []
    for meta in find_meta_files(projects):
        run = load_run(meta)
        if not run:
            continue
        analyzed.append(analyze_run(run))

    analyzed.sort(key=lambda r: r.get("first_event") or "")
    analyzed = filter_runs(analyzed, since, until, args.project)

    # Never leak tool-result text; strip any accidental fields before print.
    safe = []
    for r in analyzed:
        safe.append(
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "agent_type": r["agent_type"],
                "first_event": r["first_event"],
                "turns": r["turns"],
                "first_turn_context": r["first_turn_context"],
                "final_context": r["final_context"],
                "summed_input": r["summed_input"],
                "summed_output": r["summed_output"],
                "approx_tool_result_tokens": r["approx_tool_result_tokens"],
                "rubric_source_reads": r["rubric_source_reads"],
                "rubric_md_reads": r["rubric_md_reads"],
                "reread_ranges": r["reread_ranges"],
                "project": r["project"],
            }
        )

    if args.json:
        json.dump(safe, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print_text(safe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
