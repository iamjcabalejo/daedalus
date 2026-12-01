"""Adopt a 0.4.0 plan: turn its AC table or bullets, `### Layer:` task lists, File changes and Manual QA into contract
fences (daedalus-hardening-p1b:AC-10; plan §3.6, §3.10). Python 3.8+, stdlib only.

`adopt_text(text, slug)` is pure: it returns the new Markdown and the plan JSON, or the list of things it could not
map (`E_ADOPT_AMBIGUOUS`, with the line) and no text, so nothing is ever written from a half-understood plan. The
recognized structures are replaced in place by their fenced form (the data lives in the fence now); every other
line stays exactly where it was. The result is parsed back with `planmd.parse` and must equal what was read.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import planmd

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_CODE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_TASK_ITEM_RE = re.compile(r"^- \[( |x|X)\] ?(.*)$")
_LAYER_RE = re.compile(r"^Layer:\s*([^\s(]+)\s*(?:\(([^)]*)\))?(.*)$", re.IGNORECASE)
_TASK_BOLD_RE = re.compile(r"^\*\*(.+?)\*\*(.*)$")
_TASK_ID_HEAD_RE = re.compile(r"^([A-Z]{1,4}-?[0-9]+(?:\.[0-9]+)*)(?![\w-])[:.)]?\s*(.*)$")
_AC_REF_RE = re.compile(r"(?<![\w-])AC-([0-9]+)")
_AC_BULLET_RE = re.compile(r"^- \*\*AC-([0-9]+)(.*?)\*\*(.*)$")
_AC_CELL_RE = re.compile(r"^\*\*AC-([0-9]+)\*\*$")
_LABELS = {"create": "create", "add": "create", "new": "create", "modify": "modify", "edit": "modify",
           "change": "modify", "delete": "delete", "remove": "delete"}
_LABEL_LINE_RE = re.compile(r"^\*\*([A-Za-z]+):?\*\*:?\s*$")
_LABEL_BULLET_RE = re.compile(r"^- \*\*([A-Za-z]+):?\*\*:?\s*(.*)$")
_ITEM_RE = re.compile(r"^\s*[-*] (.*)$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_ROOTS_RE = re.compile(r"\*\*Roots?(?:\(s\))?:\*\*:?\s*(.*)$", re.IGNORECASE)
_NA_RE = re.compile(r"^\W*N/?A\b\W*(.*)$", re.IGNORECASE)
_BASE_URL_RE = re.compile(r"base url[^:]*:\**\s*(.+)$", re.IGNORECASE)
_TYPE_RE = re.compile(r"^- \*\*Type:\*\*\s*(.+)$")


class Adoption(NamedTuple):
    text: Optional[str]                 # the adopted Markdown, or None when something was ambiguous
    plan: Optional[Dict[str, Any]]      # the plan JSON (no title)
    ambiguities: List[Dict[str, Any]]   # {line, message}
    sections: List[str]                 # which sections were fenced


class _Edits:
    """Line edits on the original text: replace [start, end) with new lines (start == end inserts)."""

    def __init__(self) -> None:
        self.items: List[Tuple[int, int, int, List[str]]] = []

    def replace(self, start: int, end: int, lines: List[str]) -> None:
        self.items.append((start, end, len(self.items), lines))

    def apply(self, lines: List[str]) -> Optional[List[str]]:
        ordered = sorted(self.items, key=lambda e: (e[0], e[1], e[2]))
        previous_end = 0
        for start, end, _, _ in ordered:
            if start < previous_end:
                return None
            previous_end = end
        out = list(lines)
        for start, end, _, new in reversed(ordered):
            out[start:end] = new
        return out


def _code_mask(lines: List[str]) -> List[bool]:
    mask = [False] * len(lines)
    fence: Optional[Tuple[str, int]] = None
    for index, raw in enumerate(lines):
        line = raw.rstrip("\r")
        if fence is not None:
            mask[index] = True
            closer = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", line)
            if closer and closer.group(1)[0] == fence[0] and len(closer.group(1)) >= fence[1]:
                fence = None
            continue
        opener = _CODE_OPEN_RE.match(line)
        if opener:
            fence = (opener.group(1)[0], len(opener.group(1)))
            mask[index] = True
    return mask


def _headings(lines: List[str], mask: List[bool]) -> List[Tuple[int, int, str]]:
    found = []
    for index, raw in enumerate(lines):
        if mask[index]:
            continue
        match = _HEADING_RE.match(raw.rstrip("\r"))
        if match:
            found.append((index, len(match.group(1)), match.group(2)))
    return found


def _range_of(headings: List[Tuple[int, int, str]], position: int, total: int) -> Tuple[int, int]:
    """Lines after heading `position` up to the next heading of the same or a higher level."""
    index, level, _ = headings[position]
    for later in headings[position + 1:]:
        if later[1] <= level:
            return index + 1, later[0]
    return index + 1, total


def _find(headings: List[Tuple[int, int, str]], pattern: str) -> Optional[int]:
    for position, (_, _, title) in enumerate(headings):
        if re.search(pattern, title, re.IGNORECASE):
            return position
    return None


def _clean(lines: List[str], start: int, end: int) -> List[str]:
    return [lines[i].rstrip("\r") for i in range(start, end)]


# ---------- sections ----------

def _adopt_ac(lines: List[str], mask: List[bool], heads: List[Tuple[int, int, str]], edits: _Edits,
              amb: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    position = _find(heads, r"acceptance criteria")
    if position is None:
        amb.append({"line": 0, "message": "no `Acceptance criteria` heading"})
        return None
    start, end = _range_of(heads, position, len(lines))
    table_start = next((i for i in range(start, end) if not mask[i] and lines[i].lstrip().startswith("|")), None)
    if table_start is not None:
        table_end = table_start
        while table_end < end and not mask[table_end] and lines[table_end].lstrip().startswith("|"):
            table_end += 1
        header = planmd.split_row(lines[table_start].rstrip("\r")) or []
        separator = planmd.split_row(lines[table_start + 1].rstrip("\r")) if table_start + 1 < table_end else None
        if len(header) < 2 or separator is None or not all(re.match(r"^:?-{3,}:?$", c) for c in separator):
            amb.append({"line": table_start + 1, "message": "the AC table needs a header row (two or more columns) "
                        "and a `|---|---|` separator row"})
            return None
        items: List[Dict[str, Any]] = []
        seen = set()
        problems = len(amb)
        for index in range(table_start + 2, table_end):
            cells = planmd.split_row(lines[index].rstrip("\r")) or []
            match = _AC_CELL_RE.match(cells[0]) if cells else None
            if match is None:
                amb.append({"line": index + 1, "message": "the first cell of an AC row must be `**AC-<n>**`"})
                continue
            if len(cells) != len(header):
                amb.append({"line": index + 1, "message": f"row has {len(cells)} cells, the header has {len(header)}"})
                continue
            ident = f"AC-{int(match.group(1))}"
            if ident in seen:
                amb.append({"line": index + 1, "message": f"{ident} appears twice"})
            seen.add(ident)
            item: Dict[str, Any] = {"id": ident, "text": planmd._cell_text(cells[1])}
            if len(header) > 2:
                item["extra"] = {name: planmd._cell_text(cells[i]) for i, name in enumerate(header) if i >= 2}
            items.append(item)
        if not items and len(amb) == problems:
            amb.append({"line": table_start + 1, "message": "the AC table has no rows"})
        if len(amb) != problems:
            return None
        ac = {"format": "table", "columns": header, "items": items}
        edits.replace(table_start, table_end, planmd.render_fence("ac", ac))
        return ac
    # bullets
    bullets: List[Dict[str, Any]] = []
    spans: List[Tuple[int, int]] = []
    seen_ids = set()
    problems = len(amb)
    index = start
    while index < end:
        match = None if mask[index] else _AC_BULLET_RE.match(lines[index].rstrip("\r"))
        if match is None:
            index += 1
            continue
        stop = index + 1
        body = [re.sub(r"^[\s—–:.-]+", "", match.group(2)).strip()]
        tail = match.group(3).strip()
        first = (body[0] + (" " if body[0] and tail else "") + tail).strip()
        text_lines = [first]
        while stop < end and not mask[stop]:
            raw = lines[stop].rstrip("\r")
            if raw.startswith("  "):
                text_lines.append(raw[2:])
                stop += 1
            elif not raw.strip():
                ahead = stop + 1
                while ahead < end and not lines[ahead].strip():
                    ahead += 1
                if ahead < end and not mask[ahead] and lines[ahead].startswith("  "):
                    text_lines.append("")
                    stop += 1
                else:
                    break
            else:
                break
        ident = f"AC-{int(match.group(1))}"
        if ident in seen_ids:
            amb.append({"line": index + 1, "message": f"{ident} appears twice"})
        seen_ids.add(ident)
        text = "\n".join(text_lines).strip("\n")
        if not text.strip():
            amb.append({"line": index + 1, "message": f"{ident} has no text"})
        bullets.append({"id": ident, "text": text})
        spans.append((index, stop))
        index = stop
    if not bullets:
        amb.append({"line": heads[position][0] + 1, "message": "no AC table (`| **AC-n** | … |`) and no AC bullets "
                    "(`- **AC-n …**`) under the Acceptance criteria heading"})
        return None
    if len(amb) != problems:
        return None
    ac = {"format": "bullets", "items": bullets}
    for number, (s, e) in enumerate(spans):
        edits.replace(s, e, planmd.render_fence("ac", ac) if number == 0 else [])
    return ac


def _task_from(content: str, done: bool, layer: str) -> Dict[str, Any]:
    ident = ""
    title = content.strip()
    bold = _TASK_BOLD_RE.match(content)
    if bold:
        head = _TASK_ID_HEAD_RE.match(bold.group(1).strip())
        if head:
            ident = head.group(1)
            title = (head.group(2) + bold.group(2)).strip()
        else:
            title = (bold.group(1) + bold.group(2)).strip()
    return {"id": ident, "layer": layer, "title": title, "done": done, "files": [], "ac": []}


def _adopt_layers(lines: List[str], mask: List[bool], heads: List[Tuple[int, int, str]], ac_ids: List[str],
                  edits: _Edits, amb: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    layers: List[Dict[str, Any]] = []
    spans: List[List[Tuple[int, int]]] = []
    problems = len(amb)
    for position, (line_no, _, title) in enumerate(heads):
        match = _LAYER_RE.match(title)
        if match is None:
            continue
        name = match.group(1).strip()
        packs = [p.strip() for p in (match.group(2) or "").split(",") if p.strip()]
        start, end = _range_of(heads, position, len(lines))
        roots: List[str] = []
        for index in range(start, end):
            found = None if mask[index] else _ROOTS_RE.search(lines[index].rstrip("\r"))
            if found:
                tokens = _BACKTICK_RE.findall(found.group(1))
                roots = tokens if tokens else [p.strip() for p in found.group(1).split(",") if p.strip()]
                break
        tasks: List[Dict[str, Any]] = []
        task_spans: List[Tuple[int, int]] = []
        index = start
        while index < end:
            item = None if mask[index] else _TASK_ITEM_RE.match(lines[index].rstrip("\r"))
            if item is None:
                index += 1
                continue
            stop = index + 1
            extra: List[str] = []
            while stop < end and not mask[stop]:
                raw = lines[stop].rstrip("\r")
                if raw.startswith("  ") and raw.strip():
                    extra.append(re.sub(r"^[-*]\s+(\[[ xX]\]\s+)?", "", raw.strip()))
                    stop += 1
                elif not raw.strip():
                    ahead = stop + 1
                    while ahead < end and not lines[ahead].strip():
                        ahead += 1
                    if ahead < end and not mask[ahead] and lines[ahead].startswith("  "):
                        stop += 1
                    else:
                        break
                else:
                    break
            content = item.group(2).strip()
            if extra:
                content = (content + " " + " ".join(extra)).strip()
            task = _task_from(content, item.group(1) in ("x", "X"), name)
            if not task["title"]:
                amb.append({"line": index + 1, "message": "a checkbox task with no text"})
            refs = []
            for found_ac in _AC_REF_RE.findall(task["title"]):
                ref = f"AC-{int(found_ac)}"
                if ref in ac_ids and ref not in refs:
                    refs.append(ref)
            task["ac"] = refs
            tasks.append(task)
            task_spans.append((index, stop))
            index = stop
        if any(layer["layer"] == name for layer in layers):
            amb.append({"line": line_no + 1, "message": f"layer `{name}` has two blocks"})
        if not tasks:
            amb.append({"line": line_no + 1, "message": f"layer `{name}` has no checkbox tasks "
                        "(`- [ ] **T1 title**`)"})
        layers.append({"layer": name, "roots": roots, "packs": packs, "tasks": tasks})
        spans.append(task_spans)
    if not layers:
        amb.append({"line": 0, "message": "no `### Layer: <name> (<packs>)` block"})
    if len(amb) != problems or not layers:
        return []
    # stable ids: explicit ids stay, the rest get T<n> in order of appearance, skipping used ones
    explicit: Dict[str, str] = {}
    for layer in layers:
        for task in layer["tasks"]:
            if task["id"]:
                if task["id"] in explicit:
                    amb.append({"line": 0, "message": f"task id {task['id']} is used in layers "
                                f"`{explicit[task['id']]}` and `{layer['layer']}`; ids are unique across a plan"})
                explicit[task["id"]] = layer["layer"]
    used = set(explicit)
    counter = 0
    for layer in layers:
        for task in layer["tasks"]:
            if not task["id"]:
                counter += 1
                while f"T{counter}" in used:
                    counter += 1
                task["id"] = f"T{counter}"
                used.add(task["id"])
    for layer, task_spans in zip(layers, spans):
        fence = planmd.render_fence("tasks", layer, planmd.tasks_attrs(layer))
        for number, (s, e) in enumerate(task_spans):
            edits.replace(s, e, fence if number == 0 else [])
    return layers


def _expand_braces(path: str) -> List[str]:
    match = re.search(r"\{([^{}]*)\}", path)
    if not match:
        return [path]
    out: List[str] = []
    for option in match.group(1).split(","):
        out.extend(_expand_braces(path[:match.start()] + option.strip() + path[match.end():]))
    return out


def _is_path(token: str) -> bool:
    return bool(token) and not re.search(r"[\s()=]", token) and ("/" in token or "." in token or "*" in token)


def _adopt_files(lines: List[str], mask: List[bool], heads: List[Tuple[int, int, str]], edits: _Edits,
                 amb: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    position = _find(heads, r"file changes")
    if position is None:
        amb.append({"line": 0, "message": "no `File changes` heading"})
        return None
    start, end = _range_of(heads, position, len(lines))
    files: Dict[str, List[Dict[str, Any]]] = {"create": [], "modify": [], "delete": []}
    recognized: List[int] = []
    problems = len(amb)
    label: Optional[str] = None

    def take(index: int, text: str) -> None:
        tokens = _BACKTICK_RE.findall(text)
        paths = [t for t in tokens if _is_path(t)]
        if not paths:
            amb.append({"line": index + 1, "message": "no backticked path on this line"})
            return
        rest = ""
        if len(tokens) == 1:
            rest = text.split("`" + tokens[0] + "`", 1)[1]
            rest = re.sub(r"^[\s—–:;,-]+", "", rest).strip()
        for token in paths:
            for expanded in _expand_braces(token):
                if not any(e["path"] == expanded for e in files[label or "create"]):
                    entry: Dict[str, Any] = {"path": expanded}
                    if rest and len(paths) == 1:
                        entry["note"] = " ".join(rest.split())
                    files[label or "create"].append(entry)

    for index in range(start, end):
        if mask[index]:
            continue
        raw = lines[index].rstrip("\r")
        if not raw.strip():
            continue
        only = _LABEL_LINE_RE.match(raw)
        bullet = _LABEL_BULLET_RE.match(raw)
        if only and only.group(1).lower() in _LABELS:
            label = _LABELS[only.group(1).lower()]
            recognized.append(index)
        elif bullet and bullet.group(1).lower() in _LABELS:
            label = _LABELS[bullet.group(1).lower()]
            recognized.append(index)
            take(index, bullet.group(2))
        elif only or bullet or re.match(r"^\*\*[^*]+\*\*", raw):
            label = None          # another bold label (Not touched, Generated …) is prose
        elif label is not None:
            item = _ITEM_RE.match(raw)
            if item:
                recognized.append(index)
                take(index, item.group(1))
            elif not raw.startswith(" "):
                label = None
    if len(amb) != problems:
        return None
    if not recognized or not any(files.values()):
        amb.append({"line": heads[position][0] + 1, "message": "no **Create** / **Modify** / **Delete** label with "
                    "backticked paths under File changes"})
        return None
    fence = planmd.render_fence("files", files)
    for number, index in enumerate(recognized):
        edits.replace(index, index + 1, fence if number == 0 else [])
    return files


def _adopt_manual_qa(lines: List[str], mask: List[bool], heads: List[Tuple[int, int, str]], edits: _Edits,
                     amb: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    position = _find(heads, r"manual qa")
    if position is None:
        amb.append({"line": 0, "message": "no `Manual QA` heading"})
        return None
    start, end = _range_of(heads, position, len(lines))
    first = next((i for i in range(start, end) if not mask[i] and lines[i].strip()), None)
    if first is None:
        amb.append({"line": heads[position][0] + 1, "message": "the Manual QA section is empty (write `N/A: <why>` "
                    "or a case table)"})
        return None
    na = _NA_RE.match(lines[first].rstrip("\r").replace("**", ""))
    if na:
        remainder = re.split(r"\.(?:\s|$)", na.group(1).strip(), maxsplit=1)[0].strip().strip("()").strip()
        reason = " ".join(remainder.split())[:240] or "N/A"
        qa = {"applicable": False, "reason": reason, "cases": []}
        edits.replace(first, first, planmd.render_fence("manual_qa", qa) + [""])
        return qa
    table_start = next((i for i in range(start, end) if not mask[i] and lines[i].lstrip().startswith("|")), None)
    if table_start is None:
        amb.append({"line": first + 1, "message": "Manual QA is neither `N/A: <why>` nor a table of cases"})
        return None
    table_end = table_start
    while table_end < end and not mask[table_end] and lines[table_end].lstrip().startswith("|"):
        table_end += 1
    header = [c.lower() for c in (planmd.split_row(lines[table_start].rstrip("\r")) or [])]

    def column(prefix: str) -> Optional[int]:
        return next((i for i, name in enumerate(header) if name.startswith(prefix)), None)

    ac_i, route_i, steps_i, expected_i, mockup_i = (column("ac"), column("route"), column("steps"),
                                                    column("expected"), column("mockup"))
    if None in (ac_i, route_i, steps_i, expected_i):
        amb.append({"line": table_start + 1, "message": "the Manual QA table needs the columns AC, Route, Steps and "
                    "Expected (and optionally Mockup state)"})
        return None
    cases: List[Dict[str, Any]] = []
    problems = len(amb)
    for index in range(table_start + 2, table_end):
        cells = planmd.split_row(lines[index].rstrip("\r")) or []
        if len(cells) != len(header):
            amb.append({"line": index + 1, "message": f"row has {len(cells)} cells, the header has {len(header)}"})
            continue
        case: Dict[str, Any] = {"ac": planmd._cell_text(cells[ac_i or 0]), "route": planmd._cell_text(cells[route_i or 0]),
                                "steps": planmd._cell_text(cells[steps_i or 0]),
                                "expected": planmd._cell_text(cells[expected_i or 0])}
        if mockup_i is not None and cells[mockup_i].strip():
            case["mockup_state"] = planmd._cell_text(cells[mockup_i])
        cases.append(case)
    if len(amb) != problems:
        return None
    qa = {"applicable": True, "cases": cases}
    for index in range(start, end):
        found = None if mask[index] or index >= table_start else _BASE_URL_RE.search(lines[index].rstrip("\r"))
        if found:
            qa["base_url"] = found.group(1).strip().strip("`").strip()
            break
    edits.replace(table_start, table_end, planmd.render_fence("manual_qa", qa))
    return qa


def _workflow(lines: List[str], mask: List[bool], heads: List[Tuple[int, int, str]], slug: str) -> Dict[str, Any]:
    first_h2 = next((h[0] for h in heads if h[1] == 2), len(lines))
    header = "\n".join(lines[:first_h2])
    type_value = ""
    for index in range(first_h2):
        match = None if mask[index] else _TYPE_RE.match(lines[index].rstrip("\r"))
        if match:
            type_value = re.split(r"\s+[(—–]|[:;,]", match.group(1).strip(), maxsplit=1)[0].strip().strip("*`")
            break
    if not type_value:
        type_value = "rework" if "-rework-" in slug else "feature"
    return {"type": type_value,
            "security": "critical" if re.search(r"Security:\s*critical", header, re.IGNORECASE) else "none",
            "performance": "critical" if re.search(r"Performance:\s*critical", header, re.IGNORECASE) else "none"}


def adopt_text(text: str, slug: str) -> Adoption:
    """Adopt one plan's Markdown. Never raises on odd input: problems come back as ambiguities."""
    lines = planmd.split_lines(text)
    crlf = bool(lines) and lines[0].endswith("\r")
    mask = _code_mask(lines)
    heads = _headings(lines, mask)
    edits = _Edits()
    amb: List[Dict[str, Any]] = []
    ac = _adopt_ac(lines, mask, heads, edits, amb)
    ac_ids = [item["id"] for item in ac["items"]] if ac else []
    layers = _adopt_layers(lines, mask, heads, ac_ids, edits, amb)
    files = _adopt_files(lines, mask, heads, edits, amb)
    qa = _adopt_manual_qa(lines, mask, heads, edits, amb)
    if amb or ac is None or files is None or qa is None or not layers:
        return Adoption(None, None, sorted(amb, key=lambda a: a["line"]) or
                        [{"line": 0, "message": "the plan's structure couldn't be read"}], [])
    workflow = _workflow(lines, mask, heads, slug)
    title_line = next((h[0] for h in heads if h[1] == 1), None)
    at = (title_line + 1) if title_line is not None else 0
    following_blank = at < len(lines) and not lines[at].strip()
    edits.replace(at, at, [""] + planmd.render_fence("workflow", workflow) + ([] if following_blank else [""]))
    plan: Dict[str, Any] = {"schema": "daedalus.plan/1", "slug": slug, "workflow": workflow, "ac": ac,
                            "layers": layers, "files": files, "manual_qa": qa}
    out = edits.apply(lines)
    if out is None:
        return Adoption(None, None, [{"line": 0, "message": "two recognized structures overlap; "
                                      "separate them with a heading"}], [])
    eol = "\r" if crlf else ""
    if eol:
        out = [line if line.endswith("\r") else line + eol for line in out[:-1]] + out[-1:]
    new_text = "\n".join(out)
    try:
        parsed = planmd.parse(new_text, slug)
    except planmd.PlanGrammarError as err:
        return Adoption(None, None, [{"line": e.get("line", 0), "message": "can't write this plan in the fence "
                                      "grammar: " + str(e.get("message", ""))} for e in err.errors], [])
    if planmd.normalize(parsed) != planmd.normalize(plan):
        differing = [k for k in plan if planmd.normalize(parsed).get(k) != planmd.normalize(plan).get(k)]
        return Adoption(None, None, [{"line": 0, "message": "the fenced plan doesn't read back the same "
                                      f"({', '.join(differing)}); adopt it by hand"}], [])
    return Adoption(new_text, parsed, [], ["workflow", "ac", "tasks", "files", "manual_qa"])
