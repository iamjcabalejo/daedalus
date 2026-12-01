#!/usr/bin/env bash
# Render Grok Build (formerly Cursor) distributions from .claude/ plus grok-build-overrides/
# (plug-and-play Phase C / AC-15 + Grok Build Plugins). Paths stay .cursor* (official layout).
#
#   scripts/build-grok-build.sh           regenerate grok-build/.cursor/, grok/.grok/, plugins/daedalus-grok-build*, .cursor-plugin/
#   scripts/build-grok-build.sh --check   exit 1 if committed trees differ from a fresh build (CI)
#   scripts/build-grok-build.sh --out DIR build only the thin layer into DIR/.cursor (or DIR if it ends with .cursor)
#
# Outputs (generated, committed; never edit by hand):
#   grok-build/.cursor/                   thin layer for ./install.sh --grok-build (Agents Window; dest still .cursor/)
#   grok/.grok/rules/*.md             Terminal UI dual-surface always-apply rules
#   plugins/daedalus-grok-build/          Grok Build Plugin (marketplace / ~/.cursor/plugins/local)
#   plugins/daedalus-grok-build-qa/       Playwright QA companion plugin
#   .cursor-plugin/marketplace.json   makes this repo a Grok Build marketplace for both
#
# Thin layer:
#   rules/workflow/*.mdc, rules/stacks/*.mdc, skills/<cmd>/SKILL.md, agents/*.md, mcp.json, hooks.json
# Marketplace plugins are self-contained (rules, agents, commands, skills, hooks, scripts) with
# ${CURSOR_PLUGIN_ROOT} paths — they do not depend on a project .claude/ tree.
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 - "$@" <<'PY'
from __future__ import annotations  # Python 3.8+
import json, os, re, shutil, stat, subprocess, sys, tempfile
from pathlib import Path

hub = Path(os.environ["HUB"])
OVERRIDES = hub / "grok-build-overrides"
SRC = hub / ".claude"
MAX_RULE_LINES = 500
VERSION = "0.5.0"
REPO_URL = "https://github.com/iamjcabalejo/daedalus"
OWNER = "iamjcabalejo"
MAIN_GB = "daedalus-grok-build"
QA_GB = "daedalus-grok-build-qa"
MAIN_NAME = "daedalus"  # marketplace / install name
QA_NAME = "daedalus-qa"
QA_COMMANDS = frozenset({"manual-test"})
QA_AGENTS = frozenset({"qa-tester"})
QA_SKILLS = frozenset({"manual-qa"})
HOOK_SCRIPTS = ("session-init.sh", "audit.sh")
QA_SCRIPTS = ("workflow.py", "detect-stack.py", "artifacts.py", "lib/")
SCHEMA_SRC = ".claude/skills/workflow-artifacts/schemas/"
QA_SCHEMA_DEST = "scripts/schemas"
PLAYWRIGHT = {"command": "npx", "args": ["-y", "@playwright/mcp@latest"]}
# Square PNG — Grok Build's installed-plugins UI is more reliable with PNG than a wide SVG banner.
LOGO_SRC = hub / "docs" / "assets" / "daedalus-icon.png"
LOGO_SVG_SRC = hub / "docs" / "assets" / "daedalus-icon.svg"
# Terminal UI loads every *.md under .grok/rules/ every session — keep this set small (always-apply only).
GROK_TUI_RULES = (
    "workflow-contract",
    "token-policy",
    "compounding-dev-cycle",
    "claude-code",
    "core-standards",
    "stack-knowledge",
    "graphify",
)

FM = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)
# Same contract as detect-stack.flow_list: allow a trailing # comment; parse the [...] as JSON.
DETECT_KEY = re.compile(
    r"^[ \t]+(files|weak|signals):\s*(\[.*?\])\s*(?:#.*)?$",
    re.M,
)
REF = re.compile(
    r"(`?)(?<![\w/~}$])\.claude/(rules|skills|commands|agents|scripts)/([A-Za-z0-9_.-]+)?((?:/[A-Za-z0-9_.<>-]+)*)/?(`?)"
)
CLAUDE_FM = re.compile(
    r"^(?:tools|disallowedTools|mcpServers):.*(?:\n(?:[ \t]+.*|\n(?=[ \t])))*",
    re.M,
)
READONLY_AGENTS = frozenset({"argus", "qa-tester"})


def tracked_claude() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(hub), "ls-files", "--cached", "--others", "--exclude-standard", ".claude"],
        capture_output=True, text=True, check=True,
    ).stdout
    return [f for f in out.splitlines() if f and (hub / f).is_file()]


def put(dest: Path, data: str | bytes, executable: bool = False) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        if not data.endswith("\n"):
            data += "\n"
        dest.write_text(data, encoding="utf-8")
    else:
        dest.write_bytes(data)
    os.chmod(dest, 0o755 if executable else 0o644)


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
    """Parse a JSON array of strings (handles \\\" inside items). Empty / invalid → []."""
    try:
        value = json.loads(blob or "[]")
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]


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
    """Stable CSV for Cursor frontmatter; drop duplicates, keep first-seen order."""
    seen: set[str] = set()
    out: list[str] = []
    for pattern in patterns:
        if pattern in seen:
            continue
        seen.add(pattern)
        out.append(pattern)
    return ",".join(out)


def strip_pack_frontmatter(text: str) -> str:
    m = FM.match(text)
    return m.group(2).lstrip("\n") if m else text


def rewrite_command_body(body: str) -> str:
    text = body
    text = text.replace(
        "$ARGUMENTS",
        "*(use the text typed after this command; Grok Build skills/commands do not expand `$ARGUMENTS`)*",
    )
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
    if "Claude Code subagent" in text:
        text = text.replace("Claude Code subagent", "Grok Build command skill / subagent orchestration")
    return text


def cursor_agent(name: str, text: str) -> str:
    """Map a Claude agent to Grok Build frontmatter: keep name/description; drop tools; readonly for review/QA."""
    fields, raw, body = parse_frontmatter(text)
    description = fields.get("description") or f"Daedalus {name} role"
    cleaned = CLAUDE_FM.sub("", raw + "\n")
    kept: list[str] = []
    for line in cleaned.splitlines():
        if not line.strip():
            continue
        if re.match(r"^(name|description|model|readonly|is_background):", line):
            if line.startswith("name:") or line.startswith("description:"):
                continue
            kept.append(line)
    body = body.replace("Claude Code subagent", "Grok Build subagent")
    lines = ["---", f"name: {name}", f"description: {description}"]
    if name in READONLY_AGENTS:
        lines.append("readonly: true")
    lines.extend(kept)
    lines.append("---")
    return "\n".join(lines) + "\n\n" + body.lstrip("\n")


def command_skill(name: str, text: str) -> str:
    """Thin-layer form: Claude commands become Grok Build skills (slash invoke, disable-model-invocation)."""
    fields, _raw, body = parse_frontmatter(text)
    description = fields.get("description") or f"Daedalus /{name} workflow command"
    body = rewrite_command_body(body)
    header = (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"disable-model-invocation: true\n"
        f"---\n\n"
        f"**Grok Build skill** (from `.claude/commands/{name}.md`). Invoke as `/{name}`. "
        f"Arguments are the text typed after the command. "
        f"Scripts and shared skills live under `.claude/`; delegate to subagents by name "
        f"(`implementer`, `test-runner`, `argus`, `qa-tester`, …).\n\n"
    )
    return header + body.lstrip("\n")


def plugin_command(name: str, text: str) -> str:
    """Marketplace Grok Build Plugin command file (commands/<name>.md)."""
    fields, _raw, body = parse_frontmatter(text)
    description = fields.get("description") or f"Daedalus /{name} workflow command"
    body = rewrite_plugin_paths(rewrite_command_body(body))
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"---\n\n"
        f"**Grok Build plugin command.** Invoke as `/{name}`. "
        f"Arguments are the text typed after the command. "
        f"Scripts live under `${{CURSOR_PLUGIN_ROOT}}/scripts/`; delegate to subagents by name.\n\n"
        f"{body.lstrip(chr(10))}"
    )


def grok_tui_rule_body(name: str, text: str) -> str:
    """Plain markdown for Terminal UI (.grok/rules/*.md) — no .mdc frontmatter."""
    body = text
    m = FM.match(text)
    if m:
        body = m.group(2).lstrip("\n")
    title = {
        "workflow-contract": "Workflow contract (Grok Build)",
        "token-policy": "TokenPolicy",
        "compounding-dev-cycle": "Compounding Development Cycle",
        "claude-code": "Claude Code / Grok Build mode map",
        "core-standards": "Core Standards",
        "stack-knowledge": "Stack knowledge",
        "graphify": "Graphify (optional code graph)",
    }.get(name, f"Daedalus: {name}")
    return f"# {title}\n\n{body.rstrip()}\n"


def workflow_rule(name: str, text: str) -> str:
    body = text
    m = FM.match(text)
    if m:
        body = m.group(2).lstrip("\n")
    desc = {
        "token-policy": "Short precise replies; refine then hand off",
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
    # Cursor/Agents Window attach uses globs; pack *selection* still ignores weak-alone
    # (detect-stack / argus-prepare). Include weak so source edits load Build/Review guidance.
    body = strip_pack_frontmatter(text)
    notes = []
    if weak:
        notes.append(
            f"**Weak globs** (Cursor attach + detection tie-break; never select a pack alone): "
            f"{', '.join(f'`{w}`' for w in weak)}."
        )
    if signals:
        notes.append(f"**Signals** (dependency / content hints): {', '.join(f'`{s}`' for s in signals)}.")
    note_block = ("\n".join(notes) + "\n\n") if notes else ""
    out = (
        f"---\n"
        f"description: Daedalus stack pack `{name}` (Build / Test / Review / Commands). "
        f"Auto-attached when matching files are in context.\n"
        f"globs: {globs_csv(files + weak)}\n"
        f"alwaysApply: false\n"
        f"---\n\n"
        f"{note_block}"
        f"{body.rstrip()}\n"
    )
    lines = out.count("\n") + 1
    if lines > MAX_RULE_LINES:
        raise SystemExit(f"stack rule {name} is {lines} lines (max {MAX_RULE_LINES})")
    return out


def ships_in_qa(script: str) -> bool:
    return any(
        script == entry or (entry.endswith("/") and (script + "/").startswith(entry))
        for entry in QA_SCRIPTS
    )


def owner_of(kind: str, name: str) -> str:
    stem = name[:-3] if name.endswith(".md") else name
    if (
        (kind == "commands" and stem in QA_COMMANDS)
        or (kind == "agents" and stem in QA_AGENTS)
        or (kind == "skills" and stem in QA_SKILLS)
    ):
        return QA_GB
    return MAIN_GB


def rewrite_plugin_paths(text: str) -> str:
    """Point project-relative .claude/ paths at this Cursor plugin's files."""

    def target_for(kind: str, name: str, rest: str) -> tuple[str, bool]:
        if kind == "rules":
            if not name:
                return "${CURSOR_PLUGIN_ROOT}/rules/", True
            # Workflow rules are flattened as <name>.mdc; stacks as stack-<name>.mdc
            return f"${{CURSOR_PLUGIN_ROOT}}/rules/{name}{rest}", True
        if not name:
            return f"${{CURSOR_PLUGIN_ROOT}}/{kind}/", True
        owner = owner_of(kind, name)
        if owner == MAIN_GB or (kind == "scripts" and ships_in_qa(name + rest)):
            return f"${{CURSOR_PLUGIN_ROOT}}/{kind}/{name}{rest}", True
        stem = name[:-3] if name.endswith(".md") else name
        if kind == "commands":
            return f"the /{stem} command (plugin {QA_NAME})", False
        if kind == "agents":
            return f"the {stem} role (plugin {QA_NAME})", False
        if kind == "skills":
            return f"the {name} skill (plugin {QA_NAME})", False
        return f"the {QA_NAME} plugin's scripts/{name}{rest}", False

    def sub(m: re.Match) -> str:
        tick_open, kind, name, rest, tick_close = (
            m.group(1), m.group(2), m.group(3) or "", m.group(4) or "", m.group(5)
        )
        replacement, is_path = target_for(kind, name, rest)
        if tick_open and tick_close:
            return f"`{replacement}`" if is_path else replacement
        return (tick_open or "") + replacement + (tick_close or "")

    text = REF.sub(sub, text)
    text = text.replace("${CLAUDE_PLUGIN_ROOT}", "${CURSOR_PLUGIN_ROOT}")
    text = text.replace("CLAUDE_PLUGIN_ROOT", "CURSOR_PLUGIN_ROOT")
    return text


def strip_mcp_servers(text: str) -> str:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return text
    fm = re.sub(r"^mcpServers:\n(?:[ \t]+.*\n?)*", "", m.group(1) + "\n", flags=re.M).rstrip("\n")
    return f"---\n{fm}\n---\n" + text[m.end():]


def cursor_plugin_hooks() -> dict:
    """Native Cursor plugin hooks: sessionStart + shell/session audit. Paths use CURSOR_PLUGIN_ROOT."""
    return {
        "hooks": {
            "sessionStart": [
                {
                    "command": "\"${CURSOR_PLUGIN_ROOT}/scripts/session-init.sh\"",
                    "timeout": 10,
                }
            ],
            "beforeShellExecution": [
                {
                    "command": "\"${CURSOR_PLUGIN_ROOT}/scripts/audit.sh\"",
                    "timeout": 5,
                }
            ],
            "afterShellExecution": [
                {
                    "command": "\"${CURSOR_PLUGIN_ROOT}/scripts/audit.sh\"",
                    "timeout": 5,
                }
            ],
            "stop": [
                {
                    "command": "\"${CURSOR_PLUGIN_ROOT}/scripts/audit.sh\"",
                    "timeout": 5,
                }
            ],
            "sessionEnd": [
                {
                    "command": "\"${CURSOR_PLUGIN_ROOT}/scripts/audit.sh\"",
                    "timeout": 5,
                }
            ],
        }
    }


def plugin_contract_rule() -> str:
    """Always-on contract for the marketplace Grok Build plugin (self-contained; no .claude/ import assumed)."""
    return (
        "---\n"
        "description: Daedalus session contract for the Grok Build plugin — refine then hand off; "
        "Plan → Code → Review → QA; read the project profile before planning or coding\n"
        "alwaysApply: true\n"
        "---\n\n"
        "# Workflow contract (Grok Build plugin)\n\n"
        "This install is the **daedalus** Grok Build Plugin (`plugins/daedalus-grok-build`). "
        "Scripts live under `${CURSOR_PLUGIN_ROOT}/scripts/`.\n\n"
        "## Before planning or coding\n\n"
        "1. **Read `.workflow/profile.json`**, or run "
        "`python3 -I ${CURSOR_PLUGIN_ROOT}/scripts/detect-stack.py --stdout` (read-only). "
        "The `sessionStart` hook is fire-and-forget — do not assume its summary arrived.\n"
        "2. **Resolve config and commands** with "
        "`python3 -I ${CURSOR_PLUGIN_ROOT}/scripts/workflow.py config resolve --json` and "
        "`… config commands --json`. Run only commands reported `trusted: true` and `unsafe: false`; "
        "ask before any other, or run `/setup`.\n"
        "3. **Load pack sections** for the roots you touch (Build / Test / Review) from "
        "`${CURSOR_PLUGIN_ROOT}/skills/stacks/`, or `_generic.md` when none match.\n\n"
        "## Cycle and modes\n\n"
        "- Refine the request into a tight brief, then hand off (`token-policy`).\n"
        "- Plan → Code → Review/Test → Manual QA → Plan (`compounding-dev-cycle`).\n"
        "- Modes (`claude-code`): ASK (no edits) → PLAN (`docs/plans/**` only) → "
        "AGENT Code (`implementer` per layer, then `test-runner`) → AGENT Review (`/argus --local`) → "
        "AGENT QA (`qa-tester` when a UI is present).\n"
        "- After `/feature-plan` or `/apply-ticket`, clear context, then `/project-manager <plan-path>`.\n"
        "- Do not commit, push, or open a pull request unless the user explicitly asks.\n\n"
        "## Invoking work\n\n"
        "- Slash commands are plugin commands (`/setup`, `/feature-plan`, …). "
        "Use the text typed after the command as arguments (no `$ARGUMENTS`).\n"
        "- Delegate to subagents by name (`implementer`, `test-runner`, `argus`, `qa-tester`, "
        "`tech-stack-researcher`, `technical-writer`). `argus` and `qa-tester` are `readonly: true`.\n"
        "- Browser QA is the companion plugin **daedalus-qa** (Playwright MCP).\n"
    )


def version_mismatch() -> str:
    path = hub / ".claude/scripts/lib/version.py"
    found = (
        re.search(r'^DAEDALUS_VERSION\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8"), re.M)
        if path.is_file()
        else None
    )
    if found is None:
        return f"cannot read DAEDALUS_VERSION from {path.relative_to(hub)}"
    if found.group(1) != VERSION:
        return (
            f"version mismatch: .claude/scripts/lib/version.py says {found.group(1)}, "
            f"scripts/build-grok-build.sh VERSION says {VERSION}; set both to the same value"
        )
    return ""


def build_thin_layer(out_cursor: Path) -> None:
    """Write a complete `.cursor` thin layer into out_cursor (script-install path)."""
    if out_cursor.exists():
        shutil.rmtree(out_cursor)
    out_cursor.mkdir(parents=True)

    contract = OVERRIDES / "workflow-contract.mdc"
    if not contract.is_file():
        raise SystemExit(f"missing {contract}")
    put(out_cursor / "rules" / "workflow" / "workflow-contract.mdc", contract.read_text(encoding="utf-8"))

    for name in ("mcp.json", "hooks.json"):
        src = OVERRIDES / name
        if not src.is_file():
            raise SystemExit(f"missing {src}")
        put(out_cursor / name, json.dumps(json.loads(src.read_text(encoding="utf-8")), indent=2) + "\n")

    files = tracked_claude()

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
            raise SystemExit(f"missing agent {required} (need .claude/agents or grok-build-overrides/agents)")

    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/rules") or path.suffix != ".md":
            continue
        name = path.stem
        put(
            out_cursor / "rules" / "workflow" / f"{name}.mdc",
            workflow_rule(name, (hub / rel).read_text(encoding="utf-8")),
        )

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
        "# Generated Grok Build thin layer (Agents Window)\n\n"
        "Do not edit by hand. Regenerate with `scripts/build-grok-build.sh` from `.claude/` and `grok-build-overrides/`.\n\n"
        "**Prefer the Grok Build Plugin** for end users: install `daedalus` from this repo's "
        "`.cursor-plugin/marketplace.json` (Customize → import marketplace), or copy "
        "`plugins/daedalus-grok-build` into `~/.cursor/plugins/local/daedalus`. "
        "See the root README **Grok Build** section and `docs/guides/grok-build.md`.\n\n"
        "Script fallback: `./install.sh --project <repo> --cursor` (or `--grok`; also copies `.claude/` "
        "and Terminal UI rules under `.grok/rules/`).\n",
    )


def build_grok_tui_rules(out_grok: Path) -> None:
    """Write Terminal UI dual-surface rules into out_grok/.grok/rules/*.md (always-apply only)."""
    rules_root = out_grok / "rules"
    if out_grok.exists():
        shutil.rmtree(out_grok)
    rules_root.mkdir(parents=True)

    contract = OVERRIDES / "workflow-contract.mdc"
    if not contract.is_file():
        raise SystemExit(f"missing {contract}")
    put(rules_root / "workflow-contract.md", grok_tui_rule_body("workflow-contract", contract.read_text(encoding="utf-8")))

    files = tracked_claude()
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/rules") or path.suffix != ".md":
            continue
        name = path.stem
        if name not in GROK_TUI_RULES:
            continue
        put(
            rules_root / f"{name}.md",
            grok_tui_rule_body(name, (hub / rel).read_text(encoding="utf-8")),
        )

    put(
        out_grok / "README.md",
        "# Generated Grok Build Terminal UI rules\n\n"
        "Do not edit by hand. Regenerate with `scripts/build-grok-build.sh`.\n\n"
        "These `rules/*.md` files are the dual-surface copy of always-apply Agents Window rules "
        "(`grok-build/.cursor/rules/workflow/*.mdc`). The Terminal UI loads every `*.md` under "
        "`.grok/rules/` each session; stack packs stay Agents Window–only (`.mdc` with globs).\n\n"
        "Install: `./install.sh --project <repo> --cursor` or `--grok` copies this tree to "
        "`<repo>/.grok/`.\n"
        "Details: `docs/guides/grok-build.md`.\n",
    )


def build_marketplace_plugins(out: Path) -> None:
    """Write self-contained Grok Build Plugins under out/plugins/daedalus-grok-build{,-qa} + marketplace.json."""
    roots = {
        MAIN_GB: out / "plugins" / MAIN_GB,
        QA_GB: out / "plugins" / QA_GB,
    }
    for root in roots.values():
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)

    files = tracked_claude()

    # --- scripts + hook scripts ---
    for rel in files:
        src = hub / rel
        parts = Path(rel).parts[1:]  # drop .claude
        kind = parts[0]
        executable = bool(src.stat().st_mode & stat.S_IXUSR)
        if kind == "settings.json" or rel.endswith(("audit.log", ".DS_Store")):
            continue
        if kind == "hooks":
            if parts[-1] in HOOK_SCRIPTS:
                put(roots[MAIN_GB] / "scripts" / parts[-1], src.read_bytes(), True)
                if ships_in_qa(parts[-1]) or parts[-1] in HOOK_SCRIPTS:
                    # QA companion also needs session-init when used alone? Keep audit+session on main only.
                    # QA ships detect/workflow for /manual-test; hooks stay on main plugin.
                    pass
            continue
        if kind == "scripts":
            rel_script = "/".join(parts[1:])
            targets = [MAIN_GB]
            if ships_in_qa(rel_script):
                targets.append(QA_GB)
            data: str | bytes
            if src.suffix == ".md":
                data = rewrite_plugin_paths(src.read_text(encoding="utf-8"))
            else:
                data = src.read_bytes()
            for plugin in targets:
                put(roots[plugin].joinpath(*parts), data, executable)
            continue
        if kind == "skills" and rel.startswith(SCHEMA_SRC) and rel.endswith(".schema.json"):
            put(roots[QA_GB].joinpath(QA_SCHEMA_DEST, parts[-1]), src.read_bytes(), False)

    # --- commands → commands/ ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/commands") or path.suffix != ".md":
            continue
        name = path.stem
        plugin = owner_of("commands", name)
        put(
            roots[plugin] / "commands" / f"{name}.md",
            plugin_command(name, (hub / rel).read_text(encoding="utf-8")),
        )

    # --- agents ---
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/agents") or path.suffix != ".md":
            continue
        name = path.stem
        plugin = owner_of("agents", name)
        text = cursor_agent(name, (hub / rel).read_text(encoding="utf-8"))
        text = strip_mcp_servers(text)
        text = rewrite_plugin_paths(text)
        # Marketplace agents should not point at thin-layer .claude/.cursor paths.
        text = text.replace(
            "of the `.claude/` folder this agent was loaded from",
            "under `${CURSOR_PLUGIN_ROOT}/skills`",
        )
        put(roots[plugin] / "agents" / f"{name}.md", text)

    # Readonly overrides win content when present, then path-rewrite for plugin install.
    for name in READONLY_AGENTS:
        override = OVERRIDES / "agents" / f"{name}.md"
        if not override.is_file():
            continue
        plugin = owner_of("agents", name)
        text = rewrite_plugin_paths(override.read_text(encoding="utf-8"))
        text = re.sub(
            r"The skill lives in `skills/argus-rubric/` of the `.claude/` folder this agent was loaded from:.*?\n",
            "The skill lives under `${CURSOR_PLUGIN_ROOT}/skills/argus-rubric/` "
            "(stacks under `${CURSOR_PLUGIN_ROOT}/skills/stacks/`).\n",
            text,
            count=1,
            flags=re.S,
        )
        text = text.replace(
            "in the same `.claude/` folder",
            "under `${CURSOR_PLUGIN_ROOT}/skills/argus/domains/`",
        )
        text = text.replace(
            "Playwright is declared in `.cursor/mcp.json` for Cursor installs (this agent has no `mcpServers` frontmatter).",
            "Playwright is declared in this plugin's `mcp.json` (this agent has no `mcpServers` frontmatter).",
        )
        # Thin-layer path leftovers are not meaningful in a marketplace plugin.
        text = text.replace(" (also mirrored under `.cursor/rules/workflow/`)", "")
        text = text.replace(" or `.cursor/rules/stacks/*.mdc`", "")
        put(roots[plugin] / "agents" / f"{name}.md", text)

    # --- skills (shared knowledge; not the workflow commands) ---
    for rel in files:
        path = Path(rel)
        if len(path.parts) < 3 or path.parts[1] != "skills":
            continue
        skill_name = path.parts[2]
        plugin = owner_of("skills", skill_name)
        dest = roots[plugin].joinpath(*path.parts[1:])
        if path.suffix == ".md":
            put(dest, rewrite_plugin_paths((hub / rel).read_text(encoding="utf-8")))
        else:
            src = hub / rel
            put(dest, src.read_bytes(), bool(src.stat().st_mode & stat.S_IXUSR))

    # --- rules: contract + workflow + stacks (flattened for discovery) ---
    put(roots[MAIN_GB] / "rules" / "workflow-contract.mdc", plugin_contract_rule())
    for rel in files:
        path = Path(rel)
        if path.parent != Path(".claude/rules") or path.suffix != ".md":
            continue
        put(
            roots[MAIN_GB] / "rules" / f"{path.stem}.mdc",
            rewrite_plugin_paths(workflow_rule(path.stem, (hub / rel).read_text(encoding="utf-8"))),
        )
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
            roots[MAIN_GB] / "rules" / f"stack-{path.stem}.mdc",
            rewrite_plugin_paths(stack_rule(path.stem, text, files_g, weak, signals)),
        )

    put(
        roots[MAIN_GB] / "hooks" / "hooks.json",
        json.dumps(cursor_plugin_hooks(), indent=2) + "\n",
    )
    put(
        roots[QA_GB] / "mcp.json",
        json.dumps({"mcpServers": {"playwright": PLAYWRIGHT}}, indent=2) + "\n",
    )

    for root in roots.values():
        if LOGO_SRC.is_file():
            put(root / "assets" / "logo.png", LOGO_SRC.read_bytes())
        if LOGO_SVG_SRC.is_file():
            put(root / "assets" / "logo.svg", LOGO_SVG_SRC.read_bytes())

    meta = {
        MAIN_GB: (
            "Plug-and-play Plan → Code → Review → QA workflow for Grok Build (formerly Cursor): detects "
            "each project's stacks and commands into .workflow/profile.json, plans per layer, implements "
            "with stack packs, tests with safe commands, and reviews with Argus. Browser QA is the "
            "daedalus-qa companion."
        ),
        QA_GB: (
            "Browser QA companion for daedalus on Grok Build: the qa-tester role, the manual-qa skill and "
            "/manual-test, with the Playwright MCP server. Install only for projects with a UI."
        ),
    }
    logo_field = "assets/logo.png" if LOGO_SRC.is_file() else ("assets/logo.svg" if LOGO_SVG_SRC.is_file() else None)
    manifests = {
        MAIN_GB: {
            "name": MAIN_NAME,
            "displayName": "Daedalus",
            "version": VERSION,
            "description": meta[MAIN_GB],
            "author": {"name": OWNER},
            "repository": REPO_URL,
            "homepage": REPO_URL,
            "license": "MIT",
            "keywords": [
                "workflow",
                "planning",
                "code-review",
                "testing",
                "stack-detection",
                "argus",
            ],
            **({"logo": logo_field} if logo_field else {}),
            "rules": "rules",
            "agents": "agents",
            "skills": "skills",
            "commands": "commands",
            "hooks": "hooks/hooks.json",
        },
        QA_GB: {
            "name": QA_NAME,
            "displayName": "Daedalus QA",
            "version": VERSION,
            "description": meta[QA_GB],
            "author": {"name": OWNER},
            "repository": REPO_URL,
            "homepage": REPO_URL,
            "license": "MIT",
            "keywords": ["qa", "playwright", "browser-testing"],
            **({"logo": logo_field} if logo_field else {}),
            "agents": "agents",
            "skills": "skills",
            "commands": "commands",
            "mcpServers": "mcp.json",
        },
    }
    for key, root in roots.items():
        put(
            root / ".cursor-plugin" / "plugin.json",
            json.dumps(manifests[key], indent=2, ensure_ascii=False) + "\n",
        )

    repo_slug = REPO_URL.split("github.com/", 1)[1]
    readmes = {
        MAIN_GB: f"""# {MAIN_NAME} (Grok Build Plugin)

A plug-and-play Plan → Code → Review → QA workflow for **Grok Build** (formerly Cursor). At session start it
detects the project's stacks, commands and integrations into `.workflow/profile.json`; `/setup` confirms them.
`/feature-plan` writes a plan with one task block per layer, and `/project-manager` runs `implementer` per layer,
then `test-runner`, then an Argus review.

Plugin paths still use `.cursor-plugin/` and `~/.cursor/plugins/local` (official Grok Build layout). See
[docs.grok.com/build](https://docs.grok.com/build/agents-window/plugins) and `docs/guides/grok-build.md`.

## Install (Grok Build)

**Option A — team / local marketplace (recommended)**

1. Open **Customize** in the Grok Build sidebar.
2. Add this repository as a marketplace (import from GitHub: `{repo_slug}`), or ask a team admin to add it under
   Dashboard → Plugins & MCPs.
3. Install **daedalus** (user or project scope).
4. Projects with a UI: also install **daedalus-qa**.

**Option B — local plugin folder (development)**

```bash
mkdir -p ~/.cursor/plugins/local
rm -rf ~/.cursor/plugins/local/daedalus
cp -R plugins/daedalus-grok-build ~/.cursor/plugins/local/daedalus
# UI projects:
rm -rf ~/.cursor/plugins/local/daedalus-qa
cp -R plugins/daedalus-grok-build-qa ~/.cursor/plugins/local/daedalus-qa
```

Then **Developer: Reload Window**, open Customize, and confirm rules / commands / agents are listed.

**Option C — script thin layer** (copies into the repo; also installs `.claude/` + `.grok/rules/`):

```bash
./install.sh --project /path/to/your/repo --cursor
# or: ./install.sh --project /path/to/your/repo --grok
```

## After install

```
/setup
/feature-plan my-feature
# clear chat, then:
/project-manager docs/plans/my-feature.md
```

Generated by `scripts/build-grok-build.sh`; don't edit it here.
""",
        QA_GB: f"""# {QA_NAME} (Grok Build Plugin)

Browser QA companion for the **daedalus** Grok Build plugin. Adds `qa-tester`, the `manual-qa` skill and
`/manual-test`, with the Playwright MCP server. Needs Node.js 18+ and Chrome. Install only for UI projects.

## Install

Install **daedalus-qa** from the same Grok Build marketplace as daedalus, or copy
`plugins/daedalus-grok-build-qa` to `~/.cursor/plugins/local/daedalus-qa`.

Generated by `scripts/build-grok-build.sh`; don't edit it here.
""",
    }
    for key, root in roots.items():
        put(root / "README.md", readmes[key])

    marketplace = {
        "name": MAIN_NAME,
        "owner": {"name": OWNER},
        "metadata": {
            "description": "Daedalus plug-and-play Plan → Code → Review → QA workflow for Grok Build (formerly Cursor), plus the browser-QA companion.",
            "version": VERSION,
        },
        "plugins": [
            {
                "name": MAIN_NAME,
                "source": f"./plugins/{MAIN_GB}",
                "description": meta[MAIN_GB],
                **({"logo": f"./plugins/{MAIN_GB}/{logo_field}"} if logo_field else {}),
            },
            {
                "name": QA_NAME,
                "source": f"./plugins/{QA_GB}",
                "description": meta[QA_GB],
                **({"logo": f"./plugins/{QA_GB}/{logo_field}"} if logo_field else {}),
            },
        ],
    }
    mp_dir = out / ".cursor-plugin"
    if mp_dir.exists():
        shutil.rmtree(mp_dir)
    put(mp_dir / "marketplace.json", json.dumps(marketplace, indent=2, ensure_ascii=False) + "\n")


def skip_ephemeral(path: Path) -> bool:
    """True for bytecode / Finder junk that tests or local tools may drop into plugin trees."""
    return path.name == ".DS_Store" or path.suffix == ".pyc" or "__pycache__" in path.parts


def snapshot_tree(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not root.is_dir():
        return files
    for p in sorted(root.rglob("*")):
        if p.is_file() and not skip_ephemeral(p):
            files[str(p.relative_to(root))] = p.read_bytes()
    return files


def snapshot_thin(cursor_root: Path) -> dict[str, bytes]:
    return snapshot_tree(cursor_root)


def snapshot_grok(grok_root: Path) -> dict[str, bytes]:
    return snapshot_tree(grok_root)


def snapshot_marketplace(base: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for top in (
        Path("plugins") / MAIN_GB,
        Path("plugins") / QA_GB,
        Path(".cursor-plugin"),
    ):
        root = base / top
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file() and not skip_ephemeral(p):
                files[str(p.relative_to(base))] = p.read_bytes()
    return files


def main() -> int:
    mismatch = version_mismatch()
    if mismatch:
        print(mismatch)
        return 1

    args = sys.argv[1:]
    default_thin = hub / "grok-build" / ".cursor"
    default_grok = hub / "grok" / ".grok"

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
        build_thin_layer(out)
        print(f"built {len(snapshot_thin(out))} thin-layer files into {out}")
        return 0

    if "--check" in args:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fresh_thin = tmp_path / ".cursor"
            fresh_grok = tmp_path / ".grok"
            build_thin_layer(fresh_thin)
            build_grok_tui_rules(fresh_grok)
            build_marketplace_plugins(tmp_path)
            fresh = {f"thin:{k}": v for k, v in snapshot_thin(fresh_thin).items()}
            fresh.update({f"grok:{k}": v for k, v in snapshot_grok(fresh_grok).items()})
            fresh.update(snapshot_marketplace(tmp_path))
            committed = {f"thin:{k}": v for k, v in snapshot_thin(default_thin).items()}
            committed.update({f"grok:{k}": v for k, v in snapshot_grok(default_grok).items()})
            committed.update(snapshot_marketplace(hub))
        problems = sorted(set(fresh) ^ set(committed)) + sorted(
            k for k in set(fresh) & set(committed) if fresh[k] != committed[k]
        )
        for p in problems:
            state = "missing" if p not in committed else ("stale" if p in fresh else "extra")
            print(f"{state}: {p}")
        print(
            f"{len(fresh)} generated files, {len(problems)} out of date"
            + ("" if not problems else " — run scripts/build-grok-build.sh")
        )
        return 1 if problems else 0

    build_thin_layer(default_thin)
    build_grok_tui_rules(default_grok)
    # Remove only our Grok Build plugin outputs (never wipe Claude plugins/daedalus*).
    for name in (MAIN_GB, QA_GB):
        shutil.rmtree(hub / "plugins" / name, ignore_errors=True)
    shutil.rmtree(hub / ".cursor-plugin", ignore_errors=True)
    build_marketplace_plugins(hub)
    n_thin = len(snapshot_thin(default_thin))
    n_grok = len(snapshot_grok(default_grok))
    n_plug = len(snapshot_marketplace(hub))
    print(
        f"built {n_thin} thin-layer files into grok-build/.cursor/, "
        f"{n_grok} Terminal UI rule files into grok/.grok/, and "
        f"{n_plug} marketplace files into plugins/{MAIN_GB}/, plugins/{QA_GB}/, .cursor-plugin/"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
PY
