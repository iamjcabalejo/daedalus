"""A strict JSON Schema subset validator (daedalus-hardening-p1b:AC-1, AC-2; plan §3.2). Python 3.8+, stdlib only.

Validating keywords: type, enum, const, required, properties, additionalProperties (boolean or schema), items
(one schema; the tuple form is rejected), minItems, maxItems, minLength (code points), pattern (Python
`re.search`, unanchored), minimum, maximum, and a local `$ref` (`#`, `#/definitions/...`, `#/$defs/...`).

Annotations that validate nothing: $schema, $id, $comment, title, description, definitions, $defs.

Any other keyword, a remote or unresolvable `$ref` and an invalid `pattern` are rejected when the schema loads
(never silently ignored, fixing F4): E_SCHEMA_KEYWORD names the JSON pointer of the keyword. As in draft-07,
a `$ref` makes its sibling keywords inert.

Interfaces (plan §3.11): `load(path) -> Schema`, `compile_schema(document) -> Schema`,
`validate(instance, schema) -> List[Error]`. Errors are `Error(pointer, message, path)`: `pointer` is the JSON
pointer of the instance location, `path` the legacy dotted form (`roots[0].commands`) that validate-profile.py
prints. Load failures raise `SchemaError`, which carries `{code, message, fix}` and the schema pointer.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import unquote

E_SCHEMA_KEYWORD = "E_SCHEMA_KEYWORD"
E_SCHEMA_PATTERN = "E_SCHEMA_PATTERN"
E_SCHEMA_REF = "E_SCHEMA_REF"
E_SCHEMA_INVALID = "E_SCHEMA_INVALID"
E_SCHEMA_READ = "E_SCHEMA_READ"

TYPE_NAMES = ("null", "boolean", "object", "array", "string", "number", "integer")
VALIDATING_KEYWORDS = frozenset((
    "type", "enum", "const", "required", "properties", "additionalProperties", "items", "minItems", "maxItems",
    "minLength", "pattern", "minimum", "maximum", "$ref",
))
ANNOTATIONS = frozenset(("$schema", "$id", "$comment", "title", "description", "definitions", "$defs"))
SUPPORTED_KEYWORDS = VALIDATING_KEYWORDS | ANNOTATIONS
_PYTHON_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


class Error(NamedTuple):
    pointer: str  # JSON pointer of the instance location ("" is the root)
    message: str
    path: str = ""  # legacy dotted path ("" is the root; print it as "$")


class SchemaError(Exception):
    """A schema that can't be used: unsupported keyword, bad pattern or reference, or unreadable file."""

    def __init__(self, code: str, message: str, fix: str, pointer: str = "") -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.fix = fix
        self.pointer = pointer

    def as_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message, "fix": self.fix}


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _is_int(value: Any) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, float) and math.isfinite(value) and value == int(value))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def json_equal(left: Any, right: Any) -> bool:
    """JSON equality: false != 0, 1 == 1.0, deep for arrays and objects."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) and _is_number(right):
        return bool(left == right)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return set(left) == set(right) and all(json_equal(left[key], right[key]) for key in left)
    return type(left) is type(right) and bool(left == right)


def type_matches(value: Any, name: str) -> bool:
    if name == "integer":
        return _is_int(value)
    if name == "number":
        return _is_number(value)
    expected = _PYTHON_TYPES.get(name)
    if expected is None:
        return False
    if name != "boolean" and isinstance(value, bool):
        return False
    return isinstance(value, expected)


class Schema:
    """A loaded schema document. Construction checks it against the subset (raises SchemaError)."""

    def __init__(self, document: Any, source: Optional[str] = None) -> None:
        self.document = document
        self.source = source
        self._patterns: Dict[str, "re.Pattern[str]"] = {}
        self._refs: List[Tuple[str, str]] = []
        self._walk(document, "")
        for pointer, ref in self._refs:
            self._check_ref(ref, pointer)

    # ----- load step -----

    def _fail(self, code: str, pointer: str, message: str, fix: str) -> SchemaError:
        where = f"{self.source}: " if self.source else ""
        return SchemaError(code, f"{where}{pointer or '/'}: {message}", fix, pointer)

    def _walk(self, node: Any, pointer: str) -> None:
        if isinstance(node, bool):
            return
        if not isinstance(node, dict):
            raise self._fail(E_SCHEMA_INVALID, pointer, "a schema must be an object or a boolean",
                             "replace the value with a schema object")
        for key, value in node.items():
            where = f"{pointer}/{_escape(key)}"
            if key in ("definitions", "$defs"):
                if not isinstance(value, dict):
                    raise self._fail(E_SCHEMA_INVALID, where, f"{key} must be an object of schemas",
                                     f"make {key} an object whose values are schemas")
                for name, child in value.items():
                    self._walk(child, f"{where}/{_escape(name)}")
            elif key in ANNOTATIONS:
                continue
            elif key not in VALIDATING_KEYWORDS:
                raise self._fail(
                    E_SCHEMA_KEYWORD, where, f"keyword {key!r} is outside the supported subset",
                    "use only: " + ", ".join(sorted(VALIDATING_KEYWORDS)) + "; annotations: "
                    + ", ".join(sorted(ANNOTATIONS)) + "; or validate that rule in code")
            else:
                self._check_keyword(key, value, where)

    def _check_keyword(self, key: str, value: Any, where: str) -> None:
        def bad(message: str) -> SchemaError:
            return self._fail(E_SCHEMA_INVALID, where, message, f"fix the value of {key}")

        if key == "type":
            names = value if isinstance(value, list) else [value]
            if not names or any(not isinstance(n, str) or n not in TYPE_NAMES for n in names):
                raise bad("type must be one of " + ", ".join(TYPE_NAMES) + " or a list of them")
        elif key == "enum":
            if not isinstance(value, list):
                raise bad("enum must be an array")
        elif key == "required":
            if not isinstance(value, list) or any(not isinstance(n, str) for n in value):
                raise bad("required must be an array of strings")
        elif key == "properties":
            if not isinstance(value, dict):
                raise bad("properties must be an object of schemas")
            for name, child in value.items():
                self._walk(child, f"{where}/{_escape(name)}")
        elif key == "additionalProperties":
            self._walk(value, where)
        elif key == "items":
            if isinstance(value, list):
                raise self._fail(E_SCHEMA_KEYWORD, where, "the tuple form of items (an array) is not supported",
                                 "use one items schema, or validate positions in code")
            self._walk(value, where)
        elif key in ("minItems", "maxItems", "minLength"):
            if not _is_int(value) or value < 0:
                raise bad(f"{key} must be a non-negative integer")
        elif key in ("minimum", "maximum"):
            if not _is_number(value):
                raise bad(f"{key} must be a number")
        elif key == "pattern":
            if not isinstance(value, str):
                raise bad("pattern must be a string")
            try:
                self._patterns[value] = re.compile(value)
            except re.error as err:
                raise self._fail(E_SCHEMA_PATTERN, where, f"pattern {value!r} doesn't compile: {err}",
                                 "write a pattern both Python's re and ECMA-262 accept") from err
        elif key == "$ref":
            if not isinstance(value, str):
                raise bad("$ref must be a string")
            self._refs.append((where, value))

    def _lookup(self, ref: str) -> Any:
        """The node a local `$ref` points at, or raises KeyError / ValueError."""
        if ref == "#":
            return self.document
        if not (ref.startswith("#/definitions/") or ref.startswith("#/$defs/")):
            raise ValueError("only '#', '#/definitions/...' and '#/$defs/...' references are supported")
        node: Any = self.document
        for token in unquote(ref[2:]).split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict):
                node = node[token]
            elif isinstance(node, list):
                node = node[int(token)]
            else:
                raise KeyError(token)
        if not isinstance(node, (dict, bool)):
            raise ValueError("the reference doesn't point at a schema")
        return node

    def _check_ref(self, ref: str, pointer: str) -> None:
        try:
            target = self._lookup(ref)
        except (KeyError, IndexError, ValueError) as err:
            raise self._fail(E_SCHEMA_REF, pointer, f"$ref {ref!r} can't be used: {err}",
                             "point $ref at '#' or a local '#/definitions/<name>' that exists") from err
        seen = {id(target)}
        while isinstance(target, dict) and isinstance(target.get("$ref"), str):  # a chain of bare references
            try:
                target = self._lookup(target["$ref"])
            except (KeyError, IndexError, ValueError) as err:
                raise self._fail(E_SCHEMA_REF, pointer, f"$ref {ref!r} leads to a broken reference: {err}",
                                 "fix the chain of $ref values") from err
            if id(target) in seen:
                raise self._fail(E_SCHEMA_REF, pointer, f"$ref {ref!r} only refers to itself",
                                 "give the schema a keyword besides $ref")
            seen.add(id(target))

    # ----- validate step -----

    def validate(self, instance: Any, node: Any = None, path: str = "") -> List[Error]:
        """Every error for `instance` (not just the first). `node` defaults to the root schema; `path` is the
        legacy dotted prefix."""
        errors: List[Error] = []
        self._check(instance, self.document if node is None else node, "", path, errors)
        return errors

    def _check(self, value: Any, node: Any, pointer: str, path: str, errors: List[Error]) -> None:
        if node is True:
            return
        if node is False:
            errors.append(Error(pointer, "no value is allowed here", path))
            return
        while isinstance(node.get("$ref"), str):  # draft-07: siblings of $ref are ignored
            node = self._lookup(node["$ref"])
            if isinstance(node, bool):
                return self._check(value, node, pointer, path, errors)
        if "type" in node:
            names = node["type"] if isinstance(node["type"], list) else [node["type"]]
            if not any(type_matches(value, name) for name in names):
                errors.append(Error(pointer, f"expected {node['type']}, got {type(value).__name__}", path))
                return
        if "enum" in node and not any(json_equal(value, option) for option in node["enum"]):
            errors.append(Error(pointer, f"{value!r} not in {node['enum']}", path))
        if "const" in node and not json_equal(value, node["const"]):
            errors.append(Error(pointer, f"{value!r} is not the constant {node['const']!r}", path))
        if isinstance(value, dict):
            for key in node.get("required", []):
                if key not in value:
                    errors.append(Error(pointer, f"missing required '{key}'", path))
            props = node.get("properties", {})
            extra = node.get("additionalProperties", True)
            for key, item in value.items():
                child_pointer = f"{pointer}/{_escape(key)}"
                child_path = f"{path}.{key}" if path else key
                if key in props:
                    self._check(item, props[key], child_pointer, child_path, errors)
                elif extra is False:
                    errors.append(Error(pointer, f"unexpected property '{key}'", path))
                elif extra is not True:
                    self._check(item, extra, child_pointer, child_path, errors)
        elif isinstance(value, list):
            if "minItems" in node and len(value) < node["minItems"]:
                errors.append(Error(pointer, f"has {len(value)} items, needs at least {node['minItems']}", path))
            if "maxItems" in node and len(value) > node["maxItems"]:
                errors.append(Error(pointer, f"has {len(value)} items, allows at most {node['maxItems']}", path))
            if "items" in node:
                for index, item in enumerate(value):
                    self._check(item, node["items"], f"{pointer}/{index}", f"{path}[{index}]", errors)
        elif isinstance(value, str):
            if "minLength" in node and len(value) < node["minLength"]:
                errors.append(Error(pointer, f"is {len(value)} characters, needs at least {node['minLength']}", path))
            if "pattern" in node and not self._patterns[node["pattern"]].search(value):
                errors.append(Error(pointer, f"{value!r} doesn't match the pattern {node['pattern']!r}", path))
        if _is_number(value):
            if "minimum" in node and value < node["minimum"]:
                errors.append(Error(pointer, f"{value!r} is below the minimum {node['minimum']!r}", path))
            if "maximum" in node and value > node["maximum"]:
                errors.append(Error(pointer, f"{value!r} is above the maximum {node['maximum']!r}", path))


def compile_schema(document: Any, source: Optional[str] = None) -> Schema:
    """A Schema from an already parsed document (raises SchemaError)."""
    return Schema(document, source)


def load(path: Any) -> Schema:
    """Read and check a schema file. Raises SchemaError (E_SCHEMA_READ, E_SCHEMA_KEYWORD, E_SCHEMA_PATTERN,
    E_SCHEMA_REF, E_SCHEMA_INVALID)."""
    name = str(path)
    try:
        with open(name, encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as err:
        raise SchemaError(E_SCHEMA_READ, f"cannot read schema {name}: {err}",
                          "check the path and that the file is valid JSON") from err
    return Schema(document, name)


def validate(instance: Any, schema: Any) -> List[Error]:
    """Every error for `instance` against `schema` (a Schema, or a schema document, compiled on the way)."""
    compiled = schema if isinstance(schema, Schema) else Schema(schema)
    return compiled.validate(instance)


def format_errors(errors: List[Error]) -> List[str]:
    """The legacy one-line-per-error form used by validate-profile.py: `<path or $>: <message>`."""
    return [f"{err.path or '$'}: {err.message}" for err in errors]
