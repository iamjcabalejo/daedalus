#!/usr/bin/env bash
# Render the thin Cursor layer from .claude/ plus cursor-overrides/ (plug-and-play Phase C / AC-15).
#
#   scripts/build-cursor.sh           regenerate cursor/.cursor/
#   scripts/build-cursor.sh --check   exit 1 if the committed tree differs from a fresh build (CI)
#   scripts/build-cursor.sh --out DIR build into DIR/.cursor (or DIR if it ends with .cursor)
#
# Output (generated, committed; never edit by hand):
#   cursor/.cursor/rules/workflow/*.mdc   always-on rules from .claude/rules + workflow-contract override
#   cursor/.cursor/rules/stacks/*.mdc     stack packs auto-attached by detect.files globs
#   cursor/.cursor/skills/<cmd>/SKILL.md  slash commands as Cursor skills (disable-model-invocation)
#   cursor/.cursor/agents/*.md            all roles (Cursor Agents UI reads .cursor/agents/; argus/qa-tester
#                                         use cursor-overrides with readonly: true — Cursor ignores tools:)
#   cursor/.cursor/mcp.json               Playwright
#   cursor/.cursor/hooks.json             sessionStart fallback pointing at .claude/hooks/session-init.sh
#
# Cursor may also import .claude/skills and settings hooks; agents are emitted here so the Agents panel
# lists every role. Skills under .claude/ are not duplicated (only commands become .cursor/skills).
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 - "$@" <<'PY'
from __future__ import annotations  # Python 3.8+
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

hub = Path(os.environ["HUB"])
OVERRIDES = hub / "cursor-overrides"
SRC = hub / ".claude"
MAX_RULE_LINES = 500

FM = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)
LIST_ITEM = re.compile(r'"([^"]+)"')
DETECT_KEY = re.compile(r"^[ \t]+(files|weak|signals):\s*\[(.*?)\]\s*$", re.M)


def tracked_claude() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(hub), "ls-files", "--cached", "--others", "--exclude-standard", ".claude"],
        capture_output=True, text=True, check=True,
    ).stdout
    return [f for f in out.splitlines() if f and (hub / f).is_file()]


def put(dest: Path, data: str | bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        if not data.endswith("\n"):
            data += "\n"
        dest.write_text(data, encoding="utf-8")
    else:
        dest.write_bytes(data)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str, str]:
    """Return (simple scalar fields, raw frontmatter body, markdown body). Nested YAML is left in raw."""
    m = FM.match(text)
    if not m:
        return {}, "", text
    raw, body = m.group(1), m.group(2)
    fields: dict[str, str] = {}
    for line in raw.splitlines():
        if re.match(r"^[A-Za-z0-9_-]+:\s*", line) and not line.startswith(" ") and not line.startswith("\t"):
            key, _, val = line.partition(":")
            val = val.strip()
            if val and not val.startswith(("[", "{")):
                fields[key] = val.strip('"').strip("'")
    return fields, raw, body


def list_items(blob: str) -> list[str]:
    return LIST_ITEM.findall(blob or "")


def pack_detect(text: str) -> tuple[list[str], list[str], list[str]] | None:
    """Read detect.files / weak / signals from pack frontmatter only (never the body)."""
    m = FM.match(text)
    if not m or "detect:" not in m.group(1):
        return None
    found: dict[str, list[str]] = {}
    for match in DETECT_KEY.finditer(m.group(1)):
        found[match.group(1)] = list_items(match.group(2))
    files = found.get("files") or []
    if not files:
        return None
    return files, found.get("weak") or [], found.get("signals") or []


def globs_csv(patterns: list[str]) -> str:
    # Cursor rules docs: multiple globs as a comma-separated string.
    return ",".join(patterns)


def strip_pack_frontmatter(text: str) -> str:
    m = FM.match(text)
    return m.group(2).lstrip("\n") if m else text


def rewrite_command_body(body: str) -> str:
    text = body
    text = text.replace(
        "$ARGUMENTS",
        "*(use the text typed after this command; Cursor skills do not expand `$ARGUMENTS`)*",
    )
    # Agent-tool spawn phrasing → Cursor subagent delegation.
    text = re.sub(
        r"[Ss]pawn\s+`([^`]+)`\s+\(Agent tool\)",
        r"Delegate to the `\1` subagent",
        text,
    )
    text = re.sub(
        r"[Ss]pawn\s+\*\*`([^`]+)`\*\*\s+with the Agent tool",
        r"Delegate to the `\1` subagent",
        text,
    )
    text = re.sub(
        r"[Ss]pawn\s+`([^`]+)`\s+with(?: the)? Agent tool",
        r"Delegate to the `\1` subagent",
        text,
    )
    text = text.replace("with the Agent tool", "by delegating to the named subagent")
    text = text.replace("Agent tool", "subagent")
    # Soften Claude-only mode file pointers when the Cursor mirror exists.
    if "Claude Code subagent" in text:
        text = text.replace("Claude Code subagent", "Cursor command skill / subagent orchestration")
    return text


READONLY_AGENTS = frozenset({"argus", "qa-tester"})
# Claude-only frontmatter Cursor does not use (and nested mcpServers blocks).
CLAUDE_FM = re.compile(
    r"^(?:tools|disallowedTools|mcpServers):.*(?:\n(?:[ \t]+.*|\n(?=[ \t])))*",
    re.M,
)


def cursor_agent(name: str, text: str) -> str:
    """Map a Claude agent to Cursor frontmatter: keep name/description; drop tools; readonly for review/QA."""
    fields, raw, body = parse_frontmatter(text)
    description = fields.get("description") or f"Daedalus {name} role"
    # Drop Claude tool lists / mcpServers from the raw frontmatter; keep other scalars if any.
    cleaned = CLAUDE_FM.sub("", raw + "\n")
    kept: list[str] = []
    for line in cleaned.splitlines():
        if not line.strip():
            continue
        if re.match(r"^(name|description|model|readonly|is_background):", line):
            if line.startswith("name:") or line.startswith("description:"):
                continue  # rewritten below
            kept.append(line)
    body = body.replace("Claude Code subagent", "Cursor subagent")
    lines = ["---", f"name: {name}", f"description: {description}"]
    if name in READONLY_AGENTS:
        lines.append("readonly: true")
    lines.extend(kept)
    lines.append("---")
    return "\n".join(lines) + "\n\n" + body.lstrip("\n")


def command_skill(name: str, text: str) -> str:
    fields, _raw, body = parse_frontmatter(text)
    description = fields.get("description") or f"Daedalus /{name} workflow command"
    body = rewrite_command_body(body)
    header = (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"disable-model-invocation: true\n"
        f"---\n\n"
        f"**Cursor skill** (from `.claude/commands/{name}.md`). Invoke as `/{name}`. "
        f"Arguments are the text typed after the command. "
        f"Scripts and shared skills live under `.claude/`; delegate to subagents by name "
        f"(`implementer`, `test-runner`, `argus`, `qa-tester`, …).\n\n"
    )
    return header + body.lstrip("\n")


def workflow_rule(name: str, text: str) -> str:
    body = text
    m = FM.match(text)
    if m:
        body = m.group(2).lstrip("\n")
    desc = {
        "token-policy": "Refine the request into a tight brief, then hand off",
        "compounding-dev-cycle": "Plan → Code → Review/Test → Manual QA → Plan cycle and gates",
        "claude-code": "ASK / PLAN / AGENT mode map for Daedalus roles",
        "core-standards": "UTC, config from env, secrets, validation, parameterized queries, errors, logging",
        "stack-knowledge": "Read .workflow/profile.json and load stack pack sections before work",
        "graphify": "Optional code-graph orientation when the project has a graph",
    }.get(name, f"Daedalus workflow rule: {name}")
    return (
        f"---\n"
        f"description: {desc}\n"
        f"alwaysApply: true\n"
        f"---\n\n"
        f"{body.rstrip()}\n"
    )


def stack_rule(name: str, text: str, files: list[str], weak: list[str], signals: list[str]) -> str:
    body = strip_pack_frontmatter(text)
    notes = []
    if weak:
        notes.append(f"**Weak globs** (tie-break only in detection): {', '.join(f'`{w}`' for w in weak)}.")
    if signals:
        notes.append(f"**Signals** (dependency / content hints): {', '.join(f'`{s}`' for s in signals)}.")
    note_block = ("\n".join(notes) + "\n\n") if notes else ""
    out = (
        f"---\n"
        f"description: Daedalus stack pack `{name}` (Build / Test / Review / Commands). "
        f"Auto-attached when matching files are in context.\n"
        f"globs: {globs_csv(files)}\n"
        f"alwaysApply: false\n"
        f"---\n\n"
        f"{note_block}"
        f"{body.rstrip()}\n"
    )
    lines = out.count("\n") + 1
    if lines > MAX_RULE_LINES:
        raise SystemExit(f"stack rule {name} is {lines} lines (max {MAX_RULE_LINES})")
    return out


def build(out_cursor: Path) -> None:
    """Write a complete `.cursor` tree into out_cursor."""
    if out_cursor.exists():
        shutil.rmtree(out_cursor)
    out_cursor.mkdir(parents=True)

    # --- overrides: contract, mcp, hooks, readonly agents ---
    contract = OVERRIDES / "workflow-contract.mdc"
    if not contract.is_file():
        raise SystemExit(f"missing {contract}")
    put(out_cursor / "rules" / "workflow" / "workflow-contract.mdc", contract.read_text(encoding="utf-8"))

    for name in ("mcp.json", "hooks.json"):
        src = OVERRIDES / name
        if not src.is_file():
            raise SystemExit(f"missing {src}")
        # Normalize JSON formatting for stable --check.
        put(out_cursor / name, json.dumps(json.loads(src.read_text(encoding="utf-8")), indent=2) + "\n")

    files = tracked_claude()

    # --- agents: every role under .cursor/agents (Agents UI); overrides win for argus/qa-tester ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/agents") or path.suffix != ".md":
            continue
        name = path.stem
        override = OVERRIDES / "agents" / f"{name}.md"
        if override.is_file():
            put(out_cursor / "agents" / f"{name}.md", override.read_text(encoding="utf-8"))
        else:
            put(
                out_cursor / "agents" / f"{name}.md",
                cursor_agent(name, (hub / rel).read_text(encoding="utf-8")),
            )
    for required in READONLY_AGENTS:
        if not (out_cursor / "agents" / f"{required}.md").is_file():
            raise SystemExit(f"missing agent {required} (need .claude/agents or cursor-overrides/agents)")

    # --- always-on rules from .claude/rules ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/rules") or path.suffix != ".md":
            continue
        name = path.stem
        put(
            out_cursor / "rules" / "workflow" / f"{name}.mdc",
            workflow_rule(name, (hub / rel).read_text(encoding="utf-8")),
        )

    # --- stack packs → auto-attached rules ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/skills/stacks") or path.suffix != ".md":
            continue
        if path.name.startswith("_") or path.name in ("SKILL.md", "failure-modes.md"):
            continue
        text = (hub / rel).read_text(encoding="utf-8")
        detected = pack_detect(text)
        if not detected:
            continue
        files_g, weak, signals = detected
        put(
            out_cursor / "rules" / "stacks" / f"{path.stem}.mdc",
            stack_rule(path.stem, text, files_g, weak, signals),
        )

    # --- commands → Cursor skills ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/commands") or path.suffix != ".md":
            continue
        name = path.stem
        put(
            out_cursor / "skills" / name / "SKILL.md",
            command_skill(name, (hub / rel).read_text(encoding="utf-8")),
        )

    put(
        out_cursor / "README.md",
        "# Generated Cursor thin layer\n\n"
        "Do not edit by hand. Regenerate with `scripts/build-cursor.sh` from `.claude/` and `cursor-overrides/`.\n"
        "Install into a project with `./install.sh --project <repo> --cursor` (also copies `.claude/`).\n",
    )


def snapshot(cursor_root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not cursor_root.is_dir():
        return files
    for p in sorted(cursor_root.rglob("*")):
        if p.is_file():
            files[str(p.relative_to(cursor_root))] = p.read_bytes()
    return files


def main() -> int:
    args = sys.argv[1:]
    default_out = hub / "cursor" / ".cursor"

    if "--out" in args:
        index = args.index("--out")
        target = Path(args[index + 1]).resolve() if index + 1 < len(args) else None
        if target is None:
            print("--out needs a path", file=sys.stderr)
            return 2
        out = target if target.name == ".cursor" else target / ".cursor"
        if out.exists() and any(out.rglob("*")):
            print("--out must be empty or new", file=sys.stderr)
            return 2
        build(out)
        print(f"built {len(snapshot(out))} files into {out}")
        return 0

    if "--check" in args:
        with tempfile.TemporaryDirectory() as tmp:
            fresh_path = Path(tmp) / ".cursor"
            build(fresh_path)
            fresh, committed = snapshot(fresh_path), snapshot(default_out)
        problems = sorted(set(fresh) ^ set(committed)) + sorted(
            k for k in set(fresh) & set(committed) if fresh[k] != committed[k]
        )
        for p in problems:
            state = "missing" if p not in committed else ("stale" if p in fresh else "extra")
            print(f"{state}: {p}")
        print(
            f"{len(fresh)} generated files, {len(problems)} out of date"
            + ("" if not problems else " — run scripts/build-cursor.sh")
        )
        return 1 if problems else 0

    build(default_out)
    print(f"built {len(snapshot(default_out))} files into cursor/.cursor/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
PY
