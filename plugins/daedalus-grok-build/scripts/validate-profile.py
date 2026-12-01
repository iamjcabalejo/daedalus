#!/usr/bin/env python3
"""Validate a workflow profile (or any file) against a JSON Schema (stdlib only).

A thin wrapper over lib/schema.py, the strict draft-07 subset validator: type, enum, const, required,
properties, additionalProperties, items, minItems, maxItems, minLength, pattern, minimum, maximum and local $ref.
A schema using any other keyword is rejected up front instead of being silently half-checked.

Usage: validate-profile.py [PROFILE] [--schema SCHEMA]
       (default PROFILE: $CLAUDE_PROJECT_DIR or cwd + /.workflow/profile.json; "-" reads stdin)
Exit 0 when valid; 1 with one error per line otherwise.

Importable (bench/run.py and the probes load this file by path): `validate(value, schema, root, path, errors)`
appends one string per error to `errors`.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA = HUB / "skills" / "project-profile" / "profile.schema.json"
_SCHEMA_MODULE = Path(os.path.realpath(__file__)).parent / "lib" / "schema.py"
_module = None


def _schema_lib():
    """lib/schema.py loaded by path under a private name: no sys.path change, whoever imported this file."""
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("daedalus_lib_schema", _SCHEMA_MODULE)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {_SCHEMA_MODULE}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # the typing machinery looks the module up while the class bodies run
        spec.loader.exec_module(module)
        _module = module
    return _module


def validate(value, schema: dict, root: dict, path: str, errors: list) -> None:
    """Append `<path or $>: <message>` for every way `value` breaks `schema` (a node of `root`)."""
    lib = _schema_lib()
    try:
        compiled = lib.compile_schema(root)
    except lib.SchemaError as err:
        errors.append(f"$: schema rejected: {err.code}: {err.message}")
        return
    errors.extend(lib.format_errors(compiled.validate(value, schema, path)))


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    base = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ap.add_argument("profile", nargs="?", default=str(base / ".workflow" / "profile.json"))
    ap.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    args = ap.parse_args(argv)
    try:
        profile = json.loads(Path(args.profile).read_text(encoding="utf-8")) if args.profile != "-" else json.load(sys.stdin)
        schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"cannot read profile or schema: {err}")
        return 1
    errors: list = []
    validate(profile, schema, schema, "", errors)
    for err in errors:
        print(err)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
