"""Plan contract fences: parse a plan's Markdown into `daedalus.plan/1` JSON, and write JSON back into the fences
(daedalus-hardening-p1b:AC-8, AC-9; plan §3.6). Python 3.8+, stdlib only.

Fences are HTML comments on a line of their own:

    <!-- daedalus:contract:<section>[ key=value …] -->   …   <!-- /daedalus:contract:<section> -->

Sections: workflow, ac, tasks (one per layer: layer=, roots=, packs=), files, manual_qa, tdd_waivers. Only the
grammar of §3.6 is allowed inside a fence; everything outside the fences is prose and is never touched: `write`
keeps it byte for byte (line endings included). Marker lines inside Markdown code blocks (``` or ~~~) are examples
and are ignored.

This module is standalone: it raises `PlanGrammarError` (a list of `{line, section, message}`), and
`lib/artifacts.py` turns that into its own error codes.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

SECTIONS = ("workflow", "ac", "tasks", "files", "manual_qa", "tdd_waivers")
REQUIRED_ONCE = ("workflow", "ac", "files", "manual_qa")
FILE_LABELS = ("Create", "Modify", "Delete")
QA_COLUMNS = ("ac", "route", "steps", "expected", "mockup state")

FENCE_OPEN_RE = re.compile(r"^<!-- daedalus:contract:([A-Za-z_]+)((?: [A-Za-z_][A-Za-z0-9_]*=\S*)*) -->$")
FENCE_CLOSE_RE = re.compile(r"^<!-- /daedalus:contract:([A-Za-z_]+) -->$")
_CODE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_WORKFLOW_RE = re.compile(r"^- \*\*(Type|Tier|Security|Performance):\*\* ?(.*)$")
_AC_BULLET_RE = re.compile(r"^- \*\*AC-([0-9]+)\.\*\* ?(.*)$")
_AC_CELL_RE = re.compile(r"^\*\*AC-([0-9]+)\*\*$")
_TASK_RE = re.compile(r"^- \[( |x|X)\] \*\*([A-Za-z0-9][A-Za-z0-9._-]*)\*\* (.+)$")
_TASK_FIELD_RE = re.compile(r"^ {2,}- (files|ac|depends_on|writes): ?(.*)$")
_FILE_ITEM_RE = re.compile(r"^- `([^`]+)`(?: — (.+))?$")
_LABEL_RE = re.compile(r"^\*\*(Create|Modify|Delete)\*\*$")
_APPLICABLE_RE = re.compile(r"^- \*\*Applicable:\*\* (yes|no)(?: — (.+))?$")
_BASE_URL_RE = re.compile(r"^- \*\*Base URL:\*\* ?(.*)$")
_WAIVER_RE = re.compile(r"^- (AC-[0-9]+): (.+)$")
_BRACE_LIST_RE = re.compile(r"\{[^{}]*,[^{}]*\}")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_AC_ID_RE = re.compile(r"^AC-[0-9]+$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


class PlanGrammarError(Exception):
    """The plan's fences break the grammar; `.errors` is a list of {line, section, message} (line is 1-based, 0 when
    the problem is the plan as a whole)."""

    def __init__(self, errors: List[Dict[str, Any]]) -> None:
        first = errors[0] if errors else {"line": 0, "message": "invalid plan"}
        super().__init__(f"line {first.get('line', 0)}: {first.get('message', '')}"
                         + (f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""))
        self.errors = errors


class Fence(NamedTuple):
    section: str
    attrs: Dict[str, str]
    open_line: int    # 0-based index of the opening marker
    close_line: int   # 0-based index of the closing marker


def split_lines(text: str) -> List[str]:
    """Lines split on `\\n` only (a `\\r` stays on its line), so `"\\n".join(split_lines(t)) == t` always."""
    return text.split("\n")


def _eol(lines: List[str], index: int) -> str:
    return "\r" if lines[index].endswith("\r") else ""


def _err(errors: List[Dict[str, Any]], line: int, section: str, message: str) -> None:
    errors.append({"line": line, "section": section, "message": message})


# ---------- locating fences ----------

def locate(lines: List[str]) -> Tuple[List[Fence], List[Dict[str, Any]]]:
    """Every contract fence outside code blocks, and the structural errors (unclosed, nested, mismatched, unknown
    section, malformed marker)."""
    fences: List[Fence] = []
    errors: List[Dict[str, Any]] = []
    code: Optional[Tuple[str, int]] = None
    current: Optional[Tuple[str, Dict[str, str], int]] = None
    for index, raw in enumerate(lines):
        text = raw.strip()
        if current is None:
            if code is not None:
                closer = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", raw.rstrip("\r"))
                if closer and closer.group(1)[0] == code[0] and len(closer.group(1)) >= code[1]:
                    code = None
                continue
            opener = _CODE_OPEN_RE.match(raw)
            if opener:
                code = (opener.group(1)[0], len(opener.group(1)))
                continue
        if text.startswith("<!-- /daedalus:contract:"):
            match = FENCE_CLOSE_RE.match(text)
            if not match:
                _err(errors, index + 1, "", "malformed closing fence; use <!-- /daedalus:contract:<section> -->")
            elif current is None:
                _err(errors, index + 1, match.group(1), f"closing fence for `{match.group(1)}` has no opening fence")
            elif match.group(1) != current[0]:
                _err(errors, index + 1, current[0],
                     f"closing fence `{match.group(1)}` doesn't match the open `{current[0]}` fence "
                     f"(line {current[2] + 1})")
                current = None
            else:
                fences.append(Fence(current[0], current[1], current[2], index))
                current = None
        elif text.startswith("<!-- daedalus:contract:"):
            match = FENCE_OPEN_RE.match(text)
            if not match:
                _err(errors, index + 1, "", "malformed opening fence; use "
                     "<!-- daedalus:contract:<section> key=value … --> with no spaces inside a value")
            elif current is not None:
                _err(errors, index + 1, match.group(1),
                     f"fence `{match.group(1)}` opens inside the open `{current[0]}` fence (line {current[2] + 1})")
            elif match.group(1) not in SECTIONS:
                _err(errors, index + 1, match.group(1),
                     f"unknown section `{match.group(1)}`; use one of: {', '.join(SECTIONS)}")
            else:
                attrs: Dict[str, str] = {}
                for pair in match.group(2).split():
                    key, _, value = pair.partition("=")
                    attrs[key] = value
                current = (match.group(1), attrs, index)
    if current is not None:
        _err(errors, current[2] + 1, current[0], f"fence `{current[0]}` is never closed")
    return fences, errors


def has_fences(text: str) -> bool:
    """True when the text has at least one contract fence marker outside code blocks (even a broken one)."""
    lines = split_lines(text)
    fences, errors = locate(lines)
    return bool(fences) or bool(errors)


# ---------- table and list helpers ----------

def split_row(line: str) -> Optional[List[str]]:
    """Cells of a Markdown table row (`\\|` is a literal pipe), or None when the line isn't a row."""
    stripped = line.strip()
    if len(stripped) < 2 or not stripped.startswith("|") or not stripped.endswith("|"):
        return None
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", stripped[1:-1])]


def _is_separator(cells: List[str]) -> bool:
    return bool(cells) and all(re.match(r"^:?-{3,}:?$", cell) for cell in cells)


def _cell_text(cell: str) -> str:
    return _BR_RE.sub("\n", cell)


def _cell_out(text: str) -> str:
    return text.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _split_commas(text: str) -> List[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _backticked(text: str) -> Optional[List[str]]:
    """The backticked tokens of a `a`, `b` list, or None when anything else is in the text."""
    tokens = _BACKTICK_RE.findall(text)
    rest = _BACKTICK_RE.sub("", text)
    if not tokens or rest.replace(",", "").strip():
        return None
    return tokens


# ---------- section parsers ----------

Body = List[Tuple[int, str]]  # (1-based line number, text without a trailing \r)


def _parse_workflow(body: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    before = len(errors)
    for number, text in body:
        if not text.strip():
            continue
        match = _WORKFLOW_RE.match(text)
        if not match or not match.group(2).strip():
            _err(errors, number, "workflow", "expected `- **Type|Tier|Security|Performance:** <value>`")
            continue
        key = match.group(1).lower()
        if key in out:
            _err(errors, number, "workflow", f"`{match.group(1)}` is set twice")
        out[key] = match.group(2).strip()
    if "type" not in out and len(errors) == before:
        _err(errors, body[0][0] - 1 if body else 0, "workflow", "missing `- **Type:** <value>`")
    return out


def _parse_ac(body: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    content = [(n, t) for n, t in body if t.strip()]
    if content and content[0][1].lstrip().startswith("|"):
        return _parse_ac_table(content, errors)
    return _parse_ac_bullets(body, errors)


def _parse_ac_bullets(body: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    before = len(errors)
    seen = set()
    current: Optional[List[str]] = None
    pending: List[str] = []

    def close() -> None:
        if current is not None:
            while current and not current[-1].strip():
                current.pop()
            items[-1]["text"] = "\n".join(current)

    for number, text in body:
        if not text.strip():
            pending.append("")
            continue
        match = _AC_BULLET_RE.match(text)
        if match:
            close()
            ident = f"AC-{int(match.group(1))}"
            if ident in seen:
                _err(errors, number, "ac", f"{ident} appears twice")
            seen.add(ident)
            items.append({"id": ident, "text": ""})
            current = [match.group(2)]
            pending = []
        elif text.startswith("  ") and current is not None:
            current.extend(pending)
            pending = []
            current.append(text[2:])
        else:
            _err(errors, number, "ac", "expected `- **AC-<n>.** <text>` (continuation lines indented two spaces)")
            pending = []
    close()
    if not items and len(errors) == before:
        _err(errors, body[0][0] - 1 if body else 0, "ac", "no acceptance criteria in the fence")
    return {"format": "bullets", "items": items}


def _parse_ac_table(content: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    header = split_row(content[0][1])
    if header is None or len(header) < 2:
        _err(errors, content[0][0], "ac", "the table needs a header row with at least two columns")
        return {"format": "table", "items": []}
    if len(content) < 2 or not _is_separator(split_row(content[1][1]) or []):
        _err(errors, content[0][0], "ac", "the header row must be followed by a `|---|---|` separator row")
        return {"format": "table", "columns": header, "items": []}
    items: List[Dict[str, Any]] = []
    before = len(errors)
    seen = set()
    for number, text in content[2:]:
        cells = split_row(text)
        if cells is None:
            _err(errors, number, "ac", "expected a table row `| **AC-<n>** | <criterion> | … |`")
            continue
        if len(cells) != len(header):
            _err(errors, number, "ac", f"row has {len(cells)} cells, the header has {len(header)}")
            continue
        match = _AC_CELL_RE.match(cells[0])
        if not match:
            _err(errors, number, "ac", "the first cell must be `**AC-<n>**`")
            continue
        ident = f"AC-{int(match.group(1))}"
        if ident in seen:
            _err(errors, number, "ac", f"{ident} appears twice")
        seen.add(ident)
        item: Dict[str, Any] = {"id": ident, "text": _cell_text(cells[1])}
        if len(header) > 2:
            item["extra"] = {name: _cell_text(cells[i]) for i, name in enumerate(header) if i >= 2}
        items.append(item)
    if not items and len(errors) == before:
        _err(errors, content[0][0], "ac", "no acceptance criteria in the table")
    return {"format": "table", "columns": header, "items": items}


def _parse_task_list(body: Body, layer: str, errors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []
    for number, text in body:
        if not text.strip():
            continue
        start = _TASK_RE.match(text)
        if start:
            tasks.append({"id": start.group(2), "layer": layer, "title": start.group(3).strip(),
                          "done": start.group(1) in ("x", "X"), "files": [], "ac": []})
            continue
        field = _TASK_FIELD_RE.match(text)
        if field is None or not tasks:
            _err(errors, number, "tasks", "expected `- [ ] **<id>** <title>` or an indented "
                 "`- files|ac|depends_on|writes: …` line under a task")
            continue
        task, name, value = tasks[-1], field.group(1), field.group(2).strip()
        key = name
        if (key in ("depends_on", "writes") and key in task) or (key in ("files", "ac") and task[key]):
            _err(errors, number, "tasks", f"`{name}` is set twice for task {task['id']}")
            continue
        if name in ("files", "writes"):
            tokens = _backticked(value)
            if tokens is None:
                _err(errors, number, "tasks", f"`{name}` takes backticked paths: `- {name}: \\`a\\`, \\`b\\``")
                continue
            task[key] = tokens
        else:
            parts = _split_commas(value)
            if not parts or (name == "ac" and not all(_AC_ID_RE.match(p) for p in parts)):
                _err(errors, number, "tasks", f"`{name}` takes a comma-separated list"
                     + (" of AC-<n> ids" if name == "ac" else ""))
                continue
            task[key] = parts
    return tasks


def _parse_files(body: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"create": [], "modify": [], "delete": []}
    label: Optional[str] = None
    seen = set()
    for number, text in body:
        if not text.strip():
            continue
        match = _LABEL_RE.match(text)
        if match:
            label = match.group(1).lower()
            if label in seen:
                _err(errors, number, "files", f"label **{match.group(1)}** appears twice")
            seen.add(label)
            continue
        item = _FILE_ITEM_RE.match(text)
        if item is None or label is None:
            _err(errors, number, "files", "expected a **Create**, **Modify** or **Delete** label line, then "
                 "`- \\`<path>\\`[ — note]` lines")
            continue
        path = item.group(1)
        if _BRACE_LIST_RE.search(path):
            _err(errors, number, "files", f"brace list in `{path}`; list each path on its own line")
            continue
        entry: Dict[str, Any] = {"path": path}
        if item.group(2) and item.group(2).strip():
            entry["note"] = item.group(2).strip()
        out[label].append(entry)
    return out


def _parse_manual_qa(body: Body, errors: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"cases": []}
    before = len(errors)
    table: Body = []
    for number, text in body:
        if not text.strip():
            continue
        if text.lstrip().startswith("|"):
            table.append((number, text))
            continue
        applicable = _APPLICABLE_RE.match(text)
        base = _BASE_URL_RE.match(text)
        if applicable:
            if "applicable" in out:
                _err(errors, number, "manual_qa", "`Applicable` is set twice")
            out["applicable"] = applicable.group(1) == "yes"
            if applicable.group(2) and applicable.group(2).strip():
                out["reason"] = applicable.group(2).strip()
        elif base and base.group(1).strip():
            out["base_url"] = base.group(1).strip()
        else:
            _err(errors, number, "manual_qa", "expected `- **Applicable:** yes|no — <reason>`, "
                 "`- **Base URL:** <url>` or the case table")
    if "applicable" not in out and len(errors) == before:
        _err(errors, body[0][0] - 1 if body else 0, "manual_qa", "missing `- **Applicable:** yes|no — <reason>`")
    if table:
        header = split_row(table[0][1])
        names = tuple(c.lower() for c in header) if header else ()
        if names != QA_COLUMNS:
            _err(errors, table[0][0], "manual_qa", "the table header must be "
                 "`| AC | Route | Steps | Expected | Mockup state |`")
        elif len(table) < 2 or not _is_separator(split_row(table[1][1]) or []):
            _err(errors, table[0][0], "manual_qa", "the header row must be followed by a `|---|` separator row")
        else:
            for number, text in table[2:]:
                cells = split_row(text)
                if cells is None or len(cells) != 5:
                    _err(errors, number, "manual_qa", "expected a table row with 5 cells")
                    continue
                case: Dict[str, Any] = {"ac": _cell_text(cells[0]), "route": _cell_text(cells[1]),
                                        "steps": _cell_text(cells[2]), "expected": _cell_text(cells[3])}
                if cells[4].strip():
                    case["mockup_state"] = _cell_text(cells[4])
                out["cases"].append(case)
    return out


def _parse_waivers(body: Body, errors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for number, text in body:
        if not text.strip():
            continue
        match = _WAIVER_RE.match(text)
        if not match:
            _err(errors, number, "tdd_waivers", "expected `- AC-<n>: <reason>`")
            continue
        out.append({"ac": match.group(1), "reason": match.group(2).strip()})
    return out


def _body_of(lines: List[str], fence: Fence) -> Body:
    return [(i + 1, lines[i].rstrip("\r")) for i in range(fence.open_line + 1, fence.close_line)]


def _parse_fence(lines: List[str], fence: Fence, errors: List[Dict[str, Any]]) -> Any:
    body = _body_of(lines, fence)
    if fence.section == "workflow":
        return _parse_workflow(body, errors)
    if fence.section == "ac":
        return _parse_ac(body, errors)
    if fence.section == "files":
        return _parse_files(body, errors)
    if fence.section == "manual_qa":
        return _parse_manual_qa(body, errors)
    if fence.section == "tdd_waivers":
        return _parse_waivers(body, errors)
    layer = fence.attrs.get("layer", "")
    if not layer:
        _err(errors, fence.open_line + 1, "tasks", "a `tasks` fence needs `layer=<name>`")
    unknown = sorted(set(fence.attrs) - {"layer", "roots", "packs"})
    if unknown:
        _err(errors, fence.open_line + 1, "tasks", f"unknown attribute `{unknown[0]}`; use layer=, roots=, packs=")
    return {"layer": layer, "roots": _split_commas(fence.attrs.get("roots", "")),
            "packs": _split_commas(fence.attrs.get("packs", "")), "tasks": _parse_task_list(body, layer, errors)}


# ---------- whole plan ----------

def parse(text: str, slug: str) -> Dict[str, Any]:
    """The `daedalus.plan/1` JSON (no title: prose isn't part of it) of a fenced plan, or PlanGrammarError listing
    every grammar problem. Schema-level validity (enums, patterns) is checked by the caller."""
    lines = split_lines(text)
    fences, errors = locate(lines)
    sections: Dict[str, Any] = {}
    layers: List[Dict[str, Any]] = []
    for fence in fences:
        value = _parse_fence(lines, fence, errors)
        if fence.section == "tasks":
            if any(layer["layer"] == value["layer"] for layer in layers) and value["layer"]:
                _err(errors, fence.open_line + 1, "tasks", f"layer `{value['layer']}` has two `tasks` fences")
            layers.append(value)
        elif fence.section in sections:
            _err(errors, fence.open_line + 1, fence.section, f"`{fence.section}` fence appears twice")
        else:
            sections[fence.section] = value
    if not fences and not errors:
        _err(errors, 0, "", "no contract fences in this plan")
    elif fences:
        for name in REQUIRED_ONCE:
            if name not in sections:
                _err(errors, 0, name, f"missing the `{name}` fence")
        if not layers:
            _err(errors, 0, "tasks", "missing a `tasks` fence (one per layer)")
    seen: Dict[str, str] = {}
    for layer in layers:
        for task in layer["tasks"]:
            if task["id"] in seen:
                _err(errors, 0, "tasks", f"task id {task['id']} appears in layers `{seen[task['id']]}` and "
                     f"`{layer['layer']}`; ids are unique across a plan")
            seen[task["id"]] = layer["layer"]
    if errors:
        raise PlanGrammarError(sorted(errors, key=lambda e: (e["line"] == 0, e["line"])))
    plan: Dict[str, Any] = {"schema": "daedalus.plan/1", "slug": slug, "workflow": sections["workflow"],
                            "ac": sections["ac"], "layers": layers, "files": sections["files"],
                            "manual_qa": sections["manual_qa"]}
    if "tdd_waivers" in sections:
        plan["tdd_waivers"] = sections["tdd_waivers"]
    return plan


def normalize(plan: Dict[str, Any]) -> Dict[str, Any]:
    """The comparable form of a plan: no title, and no empty optional fields (a hand-written JSON with `"note": ""`
    or `"depends_on": []` means the same as leaving it out)."""
    out = {k: v for k, v in plan.items() if k != "title"}
    ac = dict(out.get("ac") or {})
    if ac.get("format") != "table":
        ac.pop("columns", None)
    ac["items"] = [{k: v for k, v in item.items() if not (k == "extra" and not v)} for item in ac.get("items", [])]
    out["ac"] = ac
    layers = []
    for layer in out.get("layers", []):
        tasks = [{k: v for k, v in task.items() if not (k in ("depends_on", "writes") and not v) and k != "schema"}
                 for task in layer.get("tasks", [])]
        layers.append(dict(layer, tasks=tasks))
    out["layers"] = layers
    out["files"] = {key: [{k: v for k, v in e.items() if not (k == "note" and not v)} for e in items]
                    for key, items in (out.get("files") or {}).items()}
    qa = {k: v for k, v in (out.get("manual_qa") or {}).items() if not (k in ("reason", "base_url") and not v)}
    qa["cases"] = [{k: v for k, v in case.items() if not (k == "mockup_state" and not v)}
                   for case in qa.get("cases", [])]
    out["manual_qa"] = qa
    if not out.get("tdd_waivers"):
        out.pop("tdd_waivers", None)
    return out


# ---------- rendering sections (also used by `adopt`) ----------

def _bullets_text(item_id: str, text: str) -> List[str]:
    parts = text.split("\n")
    return [f"- **{item_id}.** {parts[0]}"] + [("  " + p) if p else "" for p in parts[1:]]


def render_section(section: str, value: Any) -> List[str]:
    """The lines inside a fence for `value` (no markers). Raises ValueError when the value can't be written in the
    grammar (for example a path with a backtick)."""
    lines: List[str] = []
    if section == "workflow":
        for key, label in (("type", "Type"), ("tier", "Tier"), ("security", "Security"), ("performance", "Performance")):
            if value.get(key):
                lines.append(f"- **{label}:** {_one_line(value[key])}")
    elif section == "ac":
        if value.get("format") == "table":
            columns = list(value.get("columns") or [])
            extras = sorted({k for item in value["items"] for k in (item.get("extra") or {})})
            if len(columns) < 2:
                columns = ["AC", "Criterion"] + extras
            lines.append("| " + " | ".join(_cell_out(c) for c in columns) + " |")
            lines.append("|" + "|".join("---" for _ in columns) + "|")
            for item in value["items"]:
                cells = [f"**{item['id']}**", _cell_out(item["text"])]
                extra = item.get("extra") or {}
                cells += [_cell_out(extra.get(name, "")) for name in columns[2:]]
                lines.append("| " + " | ".join(cells) + " |")
        else:
            for item in value["items"]:
                lines.extend(_bullets_text(item["id"], item["text"]))
    elif section == "tasks":
        for task in value["tasks"]:
            lines.append(f"- [{'x' if task.get('done') else ' '}] **{task['id']}** {_one_line(task['title'])}")
            for key in ("files", "ac", "depends_on", "writes"):
                items = task.get(key) or []
                if not items:
                    continue
                if key in ("files", "writes"):
                    if any("`" in p for p in items):
                        raise ValueError(f"a path in task {task['id']} contains a backtick")
                    lines.append(f"  - {key}: " + ", ".join(f"`{p}`" for p in items))
                else:
                    lines.append(f"  - {key}: " + ", ".join(items))
    elif section == "files":
        for label in FILE_LABELS:
            entries = value.get(label.lower()) or []
            if not entries:
                continue
            if lines:
                lines.append("")
            lines.append(f"**{label}**")
            for entry in entries:
                if "`" in entry["path"]:
                    raise ValueError(f"path {entry['path']!r} contains a backtick")
                note = _one_line(entry.get("note") or "")
                lines.append(f"- `{entry['path']}`" + (f" — {note}" if note else ""))
    elif section == "manual_qa":
        reason = _one_line(value.get("reason") or "")
        lines.append(f"- **Applicable:** {'yes' if value.get('applicable') else 'no'}" + (f" — {reason}" if reason else ""))
        if value.get("base_url"):
            lines.append(f"- **Base URL:** {_one_line(value['base_url'])}")
        if value.get("cases"):
            lines += ["", "| AC | Route | Steps | Expected | Mockup state |", "|---|---|---|---|---|"]
            for case in value["cases"]:
                cells = [case["ac"], case["route"], case["steps"], case["expected"], case.get("mockup_state") or ""]
                lines.append("| " + " | ".join(_cell_out(c) for c in cells) + " |")
    elif section == "tdd_waivers":
        lines = [f"- {w['ac']}: {_one_line(w['reason'])}" for w in value]
    else:
        raise ValueError(f"unknown section {section!r}")
    return lines


def open_marker(section: str, attrs: Optional[Dict[str, str]] = None) -> str:
    parts = [f"<!-- daedalus:contract:{section}"]
    for key, value in (attrs or {}).items():
        parts.append(f"{key}={value}")
    return " ".join(parts) + " -->"


def close_marker(section: str) -> str:
    return f"<!-- /daedalus:contract:{section} -->"


def tasks_attrs(layer: Dict[str, Any]) -> Dict[str, str]:
    return {"layer": layer["layer"], "roots": ",".join(layer.get("roots") or []),
            "packs": ",".join(layer.get("packs") or [])}


def render_fence(section: str, value: Any, attrs: Optional[Dict[str, str]] = None) -> List[str]:
    """A whole fence (markers included) for `value`."""
    return [open_marker(section, attrs)] + render_section(section, value) + [close_marker(section)]


def render_all(plan: Dict[str, Any]) -> List[str]:
    """Every fence of a plan, in the canonical order, separated by blank lines."""
    blocks = [render_fence("workflow", plan["workflow"]), render_fence("ac", plan["ac"])]
    for layer in plan["layers"]:
        blocks.append(render_fence("tasks", layer, tasks_attrs(layer)))
    blocks.append(render_fence("files", plan["files"]))
    blocks.append(render_fence("manual_qa", plan["manual_qa"]))
    if plan.get("tdd_waivers"):
        blocks.append(render_fence("tdd_waivers", plan["tdd_waivers"]))
    out: List[str] = []
    for block in blocks:
        if out:
            out.append("")
        out.extend(block)
    return out


# ---------- writing JSON back into the fences ----------

def write(text: str, plan: Dict[str, Any]) -> Tuple[str, List[str]]:
    """`text` with each fence's content replaced by `plan`'s version of that section, only where it differs. Prose
    and untouched fences stay byte for byte. Returns (new text, names of the sections rewritten). Raises
    PlanGrammarError when the Markdown can't be parsed or has a fence the JSON has no section for."""
    lines = split_lines(text)
    fences, errors = locate(lines)
    values = [_parse_fence(lines, fence, errors) for fence in fences] if not errors else []
    if errors:
        raise PlanGrammarError(errors)
    layers = {layer["layer"]: layer for layer in plan.get("layers", [])}
    norm = normalize(plan)
    edits: List[Tuple[Fence, str, Optional[Dict[str, str]], List[str]]] = []
    changed: List[str] = []
    problems: List[Dict[str, Any]] = []
    used = set()
    for fence, current in zip(fences, values):
        if fence.section == "tasks":
            target = layers.get(fence.attrs.get("layer", ""))
            name = f"tasks:{fence.attrs.get('layer', '')}"
            if target is None:
                _err(problems, fence.open_line + 1, "tasks",
                     f"the JSON has no layer `{fence.attrs.get('layer', '')}`; remove the fence or add the layer")
                continue
            used.add(target["layer"])
            wanted = normalize({"layers": [target]})["layers"][0]
            attrs = tasks_attrs(target)
            if wanted == current:
                continue
            edits.append((fence, name, attrs, render_section("tasks", wanted)))
        else:
            if not plan.get(fence.section):
                _err(problems, fence.open_line + 1, fence.section,
                     f"the JSON has no `{fence.section}`; remove the fence from the Markdown")
                continue
            wanted = norm[fence.section]
            if wanted == current:
                continue
            edits.append((fence, fence.section, None, render_section(fence.section, wanted)))
    for name in layers:
        if name not in used:
            _err(problems, 0, "tasks", f"layer `{name}` has no `tasks` fence in the Markdown; add one by hand")
    if problems:
        raise PlanGrammarError(problems)
    for fence, name, attrs, inner in sorted(edits, key=lambda e: e[0].open_line, reverse=True):
        eol = _eol(lines, fence.open_line)
        replacement = [line + eol for line in inner]
        lines[fence.open_line + 1:fence.close_line] = replacement
        if attrs is not None:
            lines[fence.open_line] = open_marker(fence.section, attrs) + eol
        changed.append(name)
    changed.reverse()
    return "\n".join(lines), changed
