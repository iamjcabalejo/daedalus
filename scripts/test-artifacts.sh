#!/usr/bin/env bash
# Tests for the versioned artifact library (plan daedalus-hardening-p1b, chunk 1: AC-1, AC-2, AC-3, AC-4 and the
# interface freeze of T1). Python unittest, standard library only; no network, no model, no git needed.
#
#   scripts/test-artifacts.sh          run every test; exit 1 on any failure
#   scripts/test-artifacts.sh -v       verbose unittest output
#
# Test ids (grep for them): S-schema-subset-01..12 (AC-1: every validating keyword, every rejection at load),
# S-schema-suite-01 (AC-2: JSON-Schema-Test-Suite cases the subset covers, pinned and vendored),
# U-schema-existing-01..02 (AC-2: profile.schema.json and bench/schema/*.json load unchanged; validate-profile.py
# stays a thin wrapper with the same output), S-schema-registry-01..04 (AC-3: N, N-1 upgraded, N+1 and N-2 refused),
# U-artifacts-schemas-01..04 (AC-3: every shipped kind's schema, valid and invalid instances, the policy and trust
# contracts), U-artifacts-canonical-01..06 (AC-4: canonical JSON and digests), U-artifacts-interface-01 (T1: the
# frozen plan 3.11 signatures), U-artifacts-cli-01..03 (the artifacts.py dispatcher).
#
# Chunk 2 (T6-T9): U-artifacts-render-01..05 and U-review-check-01..03 (AC-4/AC-6: rendered reports, stale and
# edited, review body agreement), U-artifacts-extract-01..17 (AC-5: role blocks and the test-report semantic check),
# U-plan-parse-01..14 (AC-8: the fence grammar), U-plan-check-01..08 (AC-9: check and sync), U-plan-adopt-01..08
# (AC-10: adopting 0.4.0 plans, incl. a dry-run sweep over docs/plans/*.md), U-migrate-backup-01 (the backup helper).
# Fixtures: scripts/fixtures/artifacts/{plans,reports,replies}.
#
# Chunk 3 (T13, T14): U-bundle-worktree-01..06 (AC-6: `argus-bundle.sh --local --working-tree` in temporary git
# repositories: untracked and modified files in, ignored and generated files out, the developer's index untouched, a
# tree that changes mid-bundle aborts, head mode keeps 0.4.0's behavior and dirty warning, the assembled review JSON
# validates and its digests come from the bundle) and U-artifacts-qa-01..04 (AC-7: `qa-assemble`, verdict computed
# fail > blocked > pass). Those two classes build real git repositories and run bash and jq, so they need git and a
# writable temp folder: run this script outside a read-only sandbox.
#
# Chunk 4 (T14, T16): U-build-qa-scripts-02/03 (AC-7, AC-14: the QA plugin's own artifacts.py, scripts/lib/ and
# schemas run `qa-assemble` and match the main plugin's copy; without the schema copy the run fails with
# E_SCHEMA_DIR_MISSING; build-plugin.sh refuses a version.py that differs from its VERSION). These build the plugins
# into a temporary folder and need git.
#
# Isolation: every test works in temporary folders; the CLI runs with DAEDALUS_HOME and HOME pointing at them.
# Later tasks append their tests to this file.
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HUB
exec python3 -I -B - "$@" <<'PY'
from __future__ import annotations  # Python 3.8+

import copy, hashlib, importlib.util, inspect, json, math, os, re, shutil, subprocess, sys, tempfile, unicodedata
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.dont_write_bytecode = True
HUB = Path(os.environ["HUB"])
SCRIPTS = HUB / ".claude" / "scripts"
ARTIFACTS_CLI = SCRIPTS / "artifacts.py"
VALIDATE_PROFILE = SCRIPTS / "validate-profile.py"
WORKFLOW = SCRIPTS / "workflow.py"
SCHEMAS = HUB / ".claude" / "skills" / "workflow-artifacts" / "schemas"
SUITE_COMMIT = "e2a68a15cd490750fd6b95e604e4054d7d978d1f"
SUITE = HUB / "scripts" / "fixtures" / "jsonschema-suite" / SUITE_COMMIT
sys.path.insert(0, str(SCRIPTS))
from lib import artifacts, schema as schemalib, wfconfig  # noqa: E402
from lib.artifacts import ArtifactError  # noqa: E402
from lib.schema import SchemaError, compile_schema  # noqa: E402

for name in ("CLAUDE_PROJECT_DIR", "DAEDALUS_POLICY_DIR", "GIT_DIR", "GIT_WORK_TREE"):
    os.environ.pop(name, None)
ROOT = Path(os.path.realpath(tempfile.mkdtemp(prefix="daedalus-artifacts-tests-")))
SHA = "sha256:" + "a" * 64
SHA_B = "sha256:" + "b" * 64


def errors_of(doc: Any, instance: Any) -> List[schemalib.Error]:
    return compile_schema(doc).validate(instance)


def ok(doc: Any, instance: Any) -> bool:
    return not errors_of(doc, instance)


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def write_json(self, rel: str, value: Any) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def run_py(self, script: Path, *args: str, stdin: Optional[str] = None, expect: Optional[int] = 0,
               env: Optional[Dict[str, str]] = None, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
        base = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "GIT_DIR", "GIT_WORK_TREE")}
        base.update(env or {})
        result = subprocess.run([sys.executable, "-I", "-B", str(script), *args], input=stdin, capture_output=True,
                                text=True, cwd=str(cwd or self.tmp), env=base, timeout=120)
        if expect is not None:
            self.assertEqual(result.returncode, expect, result.stderr + result.stdout)
        return result


# ---------------------------------------------------------------- AC-1: the schema subset

class SchemaSubset(unittest.TestCase):
    def test_S_schema_subset_01_type(self) -> None:
        for name, good, bad in (("string", ["a", ""], [1, None, True, [], {}]),
                                ("boolean", [True, False], [0, 1, "true", None]),
                                ("null", [None], [0, False, "", []]),
                                ("object", [{}], [[], "x", None]),
                                ("array", [[]], [{}, "x", None]),
                                ("number", [1, 1.5, -2], [True, False, "1", None]),
                                ("integer", [1, 0, -3, 1.0, 2.0e3], [1.5, True, False, "1", None])):
            for value in good:
                self.assertTrue(ok({"type": name}, value), f"{name}: {value!r}")
            for value in bad:
                self.assertFalse(ok({"type": name}, value), f"{name}: {value!r}")
        self.assertTrue(ok({"type": ["string", "null"]}, None))
        self.assertTrue(ok({"type": ["string", "null"]}, "x"))
        self.assertFalse(ok({"type": ["string", "null"]}, 3))
        self.assertTrue(ok({"type": ["integer", "string"]}, 4.0))
        self.assertFalse(ok({"type": ["integer", "string"]}, True))
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"type": "int"})
        self.assertEqual(caught.exception.code, "E_SCHEMA_INVALID")

    def test_S_schema_subset_02_enum_and_const_use_json_equality(self) -> None:
        self.assertFalse(ok({"enum": [0]}, False))
        self.assertFalse(ok({"enum": [False]}, 0))
        self.assertFalse(ok({"enum": [1]}, True))
        self.assertTrue(ok({"enum": [1]}, 1.0))
        self.assertTrue(ok({"enum": [1.0]}, 1))
        self.assertTrue(ok({"enum": [None, "a", [1, {"k": 2}]]}, [1, {"k": 2.0}]))
        self.assertFalse(ok({"enum": [[0]]}, [False]))
        self.assertFalse(ok({"enum": [{"a": False}]}, {"a": 0}))
        self.assertFalse(ok({"enum": ["a", "b"]}, "c"))
        self.assertTrue(ok({"const": None}, None))
        self.assertFalse(ok({"const": 0}, False))
        self.assertFalse(ok({"const": False}, 0))
        self.assertTrue(ok({"const": 1}, 1.0))
        self.assertTrue(ok({"const": {"a": [1, 2]}}, {"a": [1.0, 2]}))
        self.assertFalse(ok({"const": {"a": [1, 2]}}, {"a": [2, 1]}))
        found = errors_of({"enum": ["a"]}, "z")
        self.assertEqual([e.pointer for e in found], [""])
        self.assertIn("not in", found[0].message)

    def test_S_schema_subset_03_required_properties_and_additional_properties(self) -> None:
        sch = {"type": "object", "required": ["a", "b"], "properties": {"a": {"type": "integer"}},
               "additionalProperties": False}
        self.assertFalse(ok(sch, {"a": 1, "b": "anything"}))  # b is required but not declared, so also unexpected
        self.assertTrue(ok({"required": ["a"], "properties": {"a": {"type": "integer"}}}, {"a": 1, "z": 1}))
        messages = [e.message for e in errors_of(sch, {"a": "x", "c": 1})]
        self.assertEqual(sorted(messages), sorted(["expected integer, got str", "missing required 'b'",
                                                   "unexpected property 'c'"]))
        with_schema = {"properties": {"a": {}}, "additionalProperties": {"type": "string", "minLength": 2}}
        self.assertTrue(ok(with_schema, {"a": 1, "x": "ab"}))
        found = errors_of(with_schema, {"a": 1, "x": "a", "y": 5})
        self.assertEqual(sorted(e.pointer for e in found), ["/x", "/y"])
        self.assertTrue(ok({"additionalProperties": True}, {"q": 1}))
        self.assertFalse(ok({"additionalProperties": False}, {"q": 1}))
        self.assertTrue(ok({"additionalProperties": False}, {}))
        self.assertTrue(ok({"required": ["a"]}, [1, 2]))  # object keywords ignore other types
        self.assertTrue(ok({"properties": {"a": False}}, {"b": 1}))
        self.assertFalse(ok({"properties": {"a": False}}, {"a": 1}))

    def test_S_schema_subset_04_items_one_schema_only(self) -> None:
        self.assertTrue(ok({"items": {"type": "integer"}}, [1, 2, 3]))
        self.assertTrue(ok({"items": {"type": "integer"}}, []))
        found = errors_of({"items": {"type": "integer"}}, [1, "x", 3, None])
        self.assertEqual([e.pointer for e in found], ["/1", "/3"])
        self.assertEqual([e.path for e in found], ["[1]", "[3]"])
        self.assertTrue(ok({"items": {"type": "integer"}}, "not an array"))
        for tuple_form in ({"items": [{"type": "integer"}]}, {"properties": {"p": {"items": [{}, {}]}}}):
            with self.assertRaises(SchemaError) as caught:
                compile_schema(tuple_form)
            self.assertEqual(caught.exception.code, "E_SCHEMA_KEYWORD")
            self.assertTrue(caught.exception.pointer.endswith("/items"))

    def test_S_schema_subset_05_min_items_and_max_items(self) -> None:
        sch = {"minItems": 1, "maxItems": 2}
        self.assertFalse(ok(sch, []))
        self.assertTrue(ok(sch, [0]))
        self.assertTrue(ok(sch, [0, 0]))
        self.assertFalse(ok(sch, [0, 0, 0]))
        self.assertTrue(ok(sch, "not an array"))
        self.assertTrue(ok({"minItems": 1.0}, [1]))
        for bad in ({"minItems": -1}, {"maxItems": "2"}, {"minItems": 1.5}, {"maxItems": True}):
            with self.assertRaises(SchemaError):
                compile_schema(bad)

    def test_S_schema_subset_06_min_length_counts_code_points_and_pattern_is_unanchored(self) -> None:
        self.assertTrue(ok({"minLength": 2}, "\U0001F4A9\U0001F4A9"))  # two astral code points, four UTF-16 units
        self.assertFalse(ok({"minLength": 3}, "\U0001F4A9\U0001F4A9"))
        self.assertFalse(ok({"minLength": 1}, ""))
        self.assertTrue(ok({"minLength": 5}, 123))  # strings only
        self.assertTrue(ok({"pattern": "b+"}, "abbbc"))  # re.search: unanchored
        self.assertFalse(ok({"pattern": "^b+$"}, "abbbc"))
        self.assertTrue(ok({"pattern": "^[a-z]+:AC-[0-9]+$"}, "plan:AC-12"))
        self.assertFalse(ok({"pattern": "^[a-z]+:AC-[0-9]+$"}, "AC-12"))
        self.assertTrue(ok({"pattern": "x"}, 5))  # strings only
        self.assertIn("doesn't match", errors_of({"pattern": "^a$"}, "b")[0].message)

    def test_S_schema_subset_07_minimum_and_maximum(self) -> None:
        sch = {"minimum": 1, "maximum": 3}
        for value in (1, 2, 3, 1.5, 3.0):
            self.assertTrue(ok(sch, value), value)
        for value in (0, 0.99, 3.01, 4):
            self.assertFalse(ok(sch, value), value)
        self.assertTrue(ok(sch, "7"))  # numbers only
        self.assertTrue(ok({"minimum": 5}, True))  # a boolean is not a number here
        self.assertTrue(ok({"maximum": 0}, True))
        with self.assertRaises(SchemaError):
            compile_schema({"minimum": "1"})

    def test_S_schema_subset_08_local_refs(self) -> None:
        sch = {"definitions": {"n": {"type": "integer"}}, "$defs": {"s": {"type": "string"}},
               "properties": {"a": {"$ref": "#/definitions/n"}, "b": {"$ref": "#/$defs/s"},
                              "c": {"$ref": "#/definitions/n", "type": "string"},  # draft-07: siblings are inert
                              "tree": {"$ref": "#"}}}
        self.assertTrue(ok(sch, {"a": 1, "b": "x", "c": 5, "tree": {"a": 2}}))
        self.assertFalse(ok(sch, {"a": "x"}))
        self.assertFalse(ok(sch, {"b": 3}))
        self.assertEqual([e.pointer for e in errors_of(sch, {"tree": {"tree": {"a": "no"}}})], ["/tree/tree/a"])
        self.assertTrue(ok({"definitions": {"a b": {"type": "null"}}, "$ref": "#/definitions/a%20b"}, None))
        self.assertTrue(ok({"definitions": {"x/y": {"type": "null"}}, "$ref": "#/definitions/x~1y"}, None))
        self.assertTrue(ok({"definitions": {"t": True, "f": False}, "properties": {"p": {"$ref": "#/definitions/t"}}},
                           {"p": 1}))
        self.assertFalse(ok({"definitions": {"t": True, "f": False}, "properties": {"p": {"$ref": "#/definitions/f"}}},
                            {"p": 1}))

    def test_S_schema_subset_09_annotations_validate_nothing(self) -> None:
        sch = {"$schema": "http://json-schema.org/draft-07/schema#", "$id": "daedalus.demo/1", "$comment": "c",
               "title": "t", "description": "d", "definitions": {"x": {"type": "string"}},
               "$defs": {"y": {"type": "integer"}}, "type": "object",
               "properties": {"p": {"title": "p", "description": "q", "type": "string"}}}
        loaded = compile_schema(sch)
        self.assertEqual(loaded.validate({"p": "x"}), [])
        self.assertEqual(loaded.validate({"p": 1})[0].pointer, "/p")
        for annotation in ("$schema", "$id", "$comment", "title", "description"):
            self.assertTrue(ok({annotation: {"anything": [1, 2]}}, 5), annotation)

    def test_S_schema_subset_10_unknown_keywords_are_rejected_at_load_with_the_pointer(self) -> None:
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"type": "object", "properties": {"name": {"type": "string", "format": "email"}}})
        err = caught.exception
        self.assertEqual((err.code, err.pointer), ("E_SCHEMA_KEYWORD", "/properties/name/format"))
        self.assertIn("/properties/name/format", err.message)
        self.assertEqual(sorted(err.as_dict()), ["code", "fix", "message"])
        self.assertTrue(err.fix)
        for keyword in ("oneOf", "anyOf", "allOf", "not", "if", "patternProperties", "uniqueItems", "multipleOf",
                        "exclusiveMinimum", "maxLength", "minProperties", "dependencies", "additionalItems",
                        "contains", "propertyNames", "default", "examples", "$anchor", "unevaluatedProperties"):
            with self.assertRaises(SchemaError, msg=keyword) as caught:
                compile_schema({"items": {keyword: 1}})
            self.assertEqual((caught.exception.code, caught.exception.pointer), ("E_SCHEMA_KEYWORD", f"/items/{keyword}"))
        # property NAMES that look like keywords are data, not keywords
        compile_schema({"properties": {"format": {"type": "string"}, "oneOf": {}, "pattern": {"type": "string"}},
                        "definitions": {"not": {"type": "null"}}})
        # a definition holding an unknown keyword is found too
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"definitions": {"d": {"$comment": "ok", "format": "x"}}})
        self.assertEqual(caught.exception.pointer, "/definitions/d/format")
        # an escaped pointer token
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"properties": {"a/b": {"format": "x"}}})
        self.assertEqual(caught.exception.pointer, "/properties/a~1b/format")

    def test_S_schema_subset_11_bad_refs_and_patterns_are_rejected_at_load(self) -> None:
        for ref in ("http://example.com/s.json", "other.json", "other.json#/definitions/a", "#/properties/a",
                    "#/definitions/missing", "#/$defs/missing", "#/definitions/a/nope"):
            with self.assertRaises(SchemaError, msg=ref) as caught:
                compile_schema({"definitions": {"a": {"type": "string"}}, "properties": {"p": {"$ref": ref}}})
            self.assertEqual((caught.exception.code, caught.exception.pointer), ("E_SCHEMA_REF", "/properties/p/$ref"), ref)
        for loop in ({"$ref": "#"}, {"definitions": {"a": {"$ref": "#/definitions/b"}, "b": {"$ref": "#/definitions/a"}},
                      "$ref": "#/definitions/a"}):
            with self.assertRaises(SchemaError) as caught:
                compile_schema(loop)
            self.assertEqual(caught.exception.code, "E_SCHEMA_REF")
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"properties": {"p": {"pattern": "(unclosed"}}})
        self.assertEqual((caught.exception.code, caught.exception.pointer), ("E_SCHEMA_PATTERN", "/properties/p/pattern"))
        with self.assertRaises(SchemaError) as caught:
            compile_schema({"pattern": 5})
        self.assertEqual(caught.exception.code, "E_SCHEMA_INVALID")
        with self.assertRaises(SchemaError) as caught:
            compile_schema("not a schema")
        self.assertEqual(caught.exception.code, "E_SCHEMA_INVALID")
        with self.assertRaises(SchemaError) as caught:
            schemalib.load(ROOT / "does-not-exist.json")
        self.assertEqual(caught.exception.code, "E_SCHEMA_READ")

    def test_S_schema_subset_12_every_error_is_reported_with_pointer_and_legacy_path(self) -> None:
        sch = {"type": "object", "required": ["id", "tags"], "additionalProperties": False,
               "properties": {"id": {"type": "integer", "minimum": 1},
                              "tags": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "^[a-z]+$"}},
                              "kind": {"enum": ["a", "b"]}}}
        found = compile_schema(sch).validate({"id": 0, "tags": ["ok", "BAD", 3], "kind": "z", "extra": 1})
        self.assertEqual(sorted((e.pointer, e.path) for e in found),
                         sorted([("/id", "id"), ("/tags/1", "tags[1]"), ("/tags/2", "tags[2]"), ("/kind", "kind"),
                                 ("", "")]))
        self.assertEqual(len(found), 5)
        self.assertEqual(schemalib.validate({"id": 1, "tags": ["a"]}, sch), [])  # a Schema or a document
        self.assertEqual(len(schemalib.validate({}, compile_schema(sch))), 2)
        self.assertEqual(schemalib.format_errors(schemalib.validate({}, sch)),
                         ["$: missing required 'id'", "$: missing required 'tags'"])
        # A pointer needs escaping for keys holding / and ~
        weird = compile_schema({"properties": {"a/b": {"type": "string"}, "c~d": {"type": "string"}}})
        self.assertEqual(sorted(e.pointer for e in weird.validate({"a/b": 1, "c~d": 2})), ["/a~1b", "/c~0d"])


# ---------------------------------------------------------------- AC-2: conformance

SUITE_FILES = ("type", "enum", "const", "required", "properties", "additionalProperties", "items", "minItems",
               "maxItems", "minLength", "pattern", "minimum", "maximum", "ref", "boolean_schema")
# Spelled out here, not imported: the selector must not trust the code under test.
SUBSET_KEYWORDS = {"type", "enum", "const", "required", "properties", "additionalProperties", "items", "minItems",
                   "maxItems", "minLength", "pattern", "minimum", "maximum", "$ref"}
SUBSET_ANNOTATIONS = {"$schema", "$comment", "title", "description"}  # `$id` is skipped: it changes ref resolution


def compatible_with_draft7(compatibility: Optional[str], version: int = 7) -> bool:
    """The suite README's isCompatible() pseudocode for draft-07."""
    if compatibility is None:
        return True
    valid = True
    for term in compatibility.split(","):
        match = re.match(r"^(<=|=)?([0-9]+)$", term.strip())
        if match is None:
            return False
        operator, number = match.group(1) or "", int(match.group(2))
        valid = version >= number if operator == "" else (version <= number if operator == "<=" else version == number)
        if version <= number:
            break
    return valid


def subset_only(node: Any) -> Optional[str]:
    """None when every schema in `node` uses only the subset; else the reason the group is skipped."""
    if isinstance(node, bool):
        return None
    if not isinstance(node, dict):
        return "not a schema"
    for key, value in node.items():
        if key in ("definitions", "$defs"):
            reasons = [subset_only(child) for child in value.values()]
        elif key in SUBSET_ANNOTATIONS:
            continue
        elif key == "$id":
            return "uses $id"
        elif key not in SUBSET_KEYWORDS:
            return f"unsupported keyword {key}"
        elif key == "properties":
            reasons = [subset_only(child) for child in value.values()]
        elif key == "additionalProperties":
            reasons = [subset_only(value)]
        elif key == "items":
            reasons = ["tuple items"] if isinstance(value, list) else [subset_only(value)]
        elif key == "$ref":
            reasons = [None if value == "#" or value.startswith(("#/definitions/", "#/$defs/")) else "remote $ref"]
        else:
            reasons = [None]
        for reason in reasons:
            if reason is not None:
                return reason
    return None


class SchemaSuite(unittest.TestCase):
    def test_S_schema_suite_01_every_selected_case_passes(self) -> None:
        self.assertTrue((SUITE / "LICENSE").is_file(), "the suite's license must be vendored with it")
        self.assertIn("MIT", (SUITE / "SOURCE.txt").read_text(encoding="utf-8"))
        selected = skipped_groups = tests_run = 0
        reasons: Dict[str, int] = {}
        per_file: Dict[str, int] = {}
        failures: List[str] = []
        for name in SUITE_FILES:
            document = json.loads((SUITE / "validation" / "tests" / f"{name}.json").read_text(encoding="utf-8"))
            per_file[name] = 0
            for group in document["tests"]:
                reason = None
                if not compatible_with_draft7(group.get("compatibility")):
                    reason = "not draft-07"
                elif group.get("tags") or group.get("externalSchemas"):
                    reason = "tags or external schemas"
                else:
                    reason = subset_only(group["schema"])
                if reason is not None:
                    skipped_groups += 1
                    reasons[reason] = reasons.get(reason, 0) + 1
                    continue
                selected += 1
                per_file[name] += 1
                try:
                    compiled = compile_schema(group["schema"])
                except SchemaError as err:
                    failures.append(f"{name}: {group['description']}: the schema was rejected: {err}")
                    continue
                for case in group["tests"]:
                    tests_run += 1
                    valid = not compiled.validate(case["data"])
                    if valid != case["valid"]:
                        failures.append(f"{name}: {group['description']}: {case['description']}: "
                                        f"expected valid={case['valid']}, got {valid}")
        print(f"JSON-Schema-Test-Suite {SUITE_COMMIT[:12]}: {selected} groups selected ({tests_run} tests), "
              f"{skipped_groups} skipped; skipped by reason: " + ", ".join(f"{k}={v}" for k, v in sorted(reasons.items())))
        self.assertEqual(failures, [], "\n" + "\n".join(failures))
        self.assertEqual([n for n, count in per_file.items() if count == 0], [],
                         "every vendored file must contribute at least one selected group")
        self.assertGreaterEqual(selected, 60)
        self.assertGreaterEqual(tests_run, 250)


class ExistingSchemas(TempCase):
    def test_U_schema_existing_01_profile_and_bench_schemas_load_unchanged(self) -> None:
        files = [HUB / ".claude" / "skills" / "project-profile" / "profile.schema.json"] + \
            sorted((HUB / "bench" / "schema").glob("*.schema.json"))
        self.assertEqual(len(files), 7)
        for path in files:
            loaded = schemalib.load(path)  # raises on any keyword outside the subset
            self.assertEqual(loaded.source, str(path))
        profile_schema = schemalib.load(files[0])
        detected = self.run_py(SCRIPTS / "detect-stack.py", "--stdout", "--root", str(HUB)).stdout
        self.assertEqual(profile_schema.validate(json.loads(detected)), [], "the hub's own detected profile")

    def test_U_schema_existing_02_validate_profile_is_a_thin_wrapper_with_the_old_output(self) -> None:
        body = (SCRIPTS / "validate-profile.py").read_text(encoding="utf-8")
        self.assertIn("lib/schema.py", body)
        self.assertLess(len(body.splitlines()), 100)
        detected = self.run_py(SCRIPTS / "detect-stack.py", "--stdout", "--root", str(HUB)).stdout
        good = self.tmp / "profile.json"
        good.write_text(detected, encoding="utf-8")
        done = self.run_py(VALIDATE_PROFILE, str(good))
        self.assertEqual(done.stdout, "")
        bad = json.loads(detected)
        bad["schema"] = 2
        bad["roots"][0]["commands"] = []
        bad["unexpected"] = True
        del bad["gaps"]
        broken = self.tmp / "broken.json"
        broken.write_text(json.dumps(bad), encoding="utf-8")
        failed = self.run_py(VALIDATE_PROFILE, str(broken), expect=1)
        self.assertEqual(failed.stdout.splitlines(),
                         ["$: missing required 'gaps'", "schema: 2 not in [1]",
                          "roots[0].commands: expected object, got list", "$: unexpected property 'unexpected'"])
        self.assertEqual(self.run_py(VALIDATE_PROFILE, "-", stdin=detected).returncode, 0)
        missing = self.run_py(VALIDATE_PROFILE, str(self.tmp / "nope.json"), expect=1)
        self.assertTrue(missing.stdout.startswith("cannot read profile or schema:"))
        # --schema takes another schema; a schema outside the subset is rejected instead of half-checked
        other = self.write_json("other.schema.json", {"type": "object", "properties": {"n": {"type": "integer"}}})
        instance = self.write_json("instance.json", {"n": "x"})
        self.assertEqual(self.run_py(VALIDATE_PROFILE, str(instance), "--schema", str(other), expect=1).stdout,
                         "n: expected integer, got str\n")
        loose = self.write_json("loose.schema.json", {"type": "object", "properties": {"n": {"format": "email"}}})
        rejected = self.run_py(VALIDATE_PROFILE, str(instance), "--schema", str(loose), expect=1)
        self.assertIn("E_SCHEMA_KEYWORD", rejected.stdout)
        self.assertIn("/properties/n/format", rejected.stdout)
        # the importable form bench/run.py and the probes use
        spec = importlib.util.spec_from_file_location("vp_under_test", VALIDATE_PROFILE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        collected: List[str] = []
        sch = json.loads(other.read_text())
        module.validate({"n": "x"}, sch, sch, "", collected)
        self.assertEqual(collected, ["n: expected integer, got str"])


# ---------------------------------------------------------------- AC-3: registry and versions

class Registry(TempCase):
    """S-schema-registry-01..04 on throwaway kinds, so the shipped registry stays untouched."""

    def setUp(self) -> None:
        super().setUp()
        self.kind = "synth" + os.path.basename(str(self.tmp)).replace("_", "").replace("case-", "").lower()
        self.kind = re.sub(r"[^a-z0-9-]", "", self.kind)

    def tearDown(self) -> None:
        artifacts._REGISTRY.pop(self.kind, None)

    def schema_file(self, major: int, extra: Optional[Dict[str, Any]] = None) -> Path:
        props = {"schema": {"type": "string", "const": f"daedalus.{self.kind}/{major}"}, "name": {"type": "string"}}
        props.update(extra or {})
        return self.write_json(f"{self.kind}.v{major}.schema.json", {
            "$schema": "http://json-schema.org/draft-07/schema#", "type": "object", "additionalProperties": False,
            "required": ["schema", "name"] + sorted(extra or {}), "properties": props})

    def make_kind(self, majors: int) -> None:
        for major in range(1, majors + 1):
            artifacts.register_kind(self.kind, major, self.schema_file(major, {"extra": {"type": "integer"}} if major >= 2 else None))
        for major in range(1, majors):
            artifacts.register_upgrader(self.kind, major, lambda doc: dict(doc, extra=0))

    def doc(self, major: int, **more: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {"schema": f"daedalus.{self.kind}/{major}", "name": "n"}
        out.update(more)
        return out

    def test_S_schema_registry_01_the_current_major_loads_as_written(self) -> None:
        self.make_kind(2)
        self.assertEqual(artifacts.current_major(self.kind), 2)
        path = self.write_json("cur.json", self.doc(2, extra=5))
        self.assertEqual(artifacts.load(path), self.doc(2, extra=5))
        self.assertEqual(artifacts.load(path, self.kind)["extra"], 5)
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(path, "plan")
        self.assertEqual(caught.exception.code, "E_ARTIFACT_KIND")
        bad = self.write_json("bad.json", self.doc(2))  # `extra` is required in /2
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(bad)
        self.assertEqual(caught.exception.code, "E_ARTIFACT_INVALID")
        self.assertEqual(caught.exception.errors[0]["pointer"], "/")
        self.assertIn("missing required 'extra'", caught.exception.errors[0]["message"])
        for unknown in ({"schema": "daedalus.nokind/1"}, {"schema": "plan/1"}, {"name": "x"}, {"schema": 1}):
            with self.assertRaises(ArtifactError) as caught:
                artifacts.load(self.write_json("u.json", unknown))
            self.assertEqual(caught.exception.code, "E_ARTIFACT_KIND")

    def test_S_schema_registry_02_n_minus_1_is_validated_against_its_own_schema_then_upgraded(self) -> None:
        self.make_kind(2)
        old = self.write_json("old.json", self.doc(1))
        before = old.read_bytes()
        upgraded = artifacts.load(old)
        self.assertEqual(upgraded, self.doc(2, extra=0))  # in memory: the schema id moved to /2
        self.assertEqual(old.read_bytes(), before)  # the file is untouched
        invalid_old = self.write_json("old-bad.json", {"schema": f"daedalus.{self.kind}/1"})  # no `name`
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(invalid_old)
        self.assertEqual(caught.exception.code, "E_ARTIFACT_INVALID")
        self.assertIn("missing required 'name'", caught.exception.message)
        # an upgrader that produces an invalid document is a bug the loader reports, not hides
        artifacts.register_upgrader(self.kind, 1, lambda doc: dict(doc, extra="not an integer"))
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(old)
        self.assertEqual(caught.exception.code, "E_ARTIFACT_UPGRADE")
        artifacts._entry(self.kind).upgraders.clear()
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(old)
        self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")

    def test_S_schema_registry_03_a_newer_major_is_refused_with_a_fix(self) -> None:
        self.make_kind(2)
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(self.write_json("new.json", self.doc(3, extra=1)))
        err = caught.exception
        self.assertEqual(err.code, "E_SCHEMA_VERSION")
        self.assertIn("newer Daedalus", err.message)
        self.assertIn("/1 and /2", err.message)
        self.assertIn("upgrade Daedalus", err.fix)
        self.assertEqual(sorted(err.as_dict()), ["code", "fix", "message"])

    def test_S_schema_registry_04_older_than_n_minus_1_is_refused_with_a_fix(self) -> None:
        self.make_kind(3)
        self.assertEqual(artifacts.load(self.write_json("n1.json", self.doc(2, extra=1)))["schema"], f"daedalus.{self.kind}/3")
        with self.assertRaises(ArtifactError) as caught:
            artifacts.load(self.write_json("n2.json", self.doc(1)))
        err = caught.exception
        self.assertEqual(err.code, "E_SCHEMA_VERSION")
        self.assertIn("older", err.message)
        self.assertIn("migrate", err.fix)
        for major in (0, 4, 99):
            with self.assertRaises(ArtifactError) as caught:
                artifacts.load(self.write_json("x.json", self.doc(major)))
            self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")
        # the shipped kinds sit at /1: /0 and /2 are both refused
        for major in (0, 2):
            with self.assertRaises(ArtifactError) as caught:
                artifacts.load(self.write_json("p.json", {"schema": f"daedalus.plan/{major}"}))
            self.assertEqual(caught.exception.code, "E_SCHEMA_VERSION")
        self.assertIn("reads /1", caught.exception.message)


# ---------------------------------------------------------------- AC-3: the shipped schemas

def sample(kind: str) -> Dict[str, Any]:
    """One minimal valid instance per shipped kind."""
    fingerprint = {"overall": SHA, "roots": {".": SHA_B}}
    task = {"id": "T1", "layer": "lib", "title": "Do it", "done": False, "files": ["a.py"], "ac": ["AC-1"]}
    finding = {"id": "abc1234-1", "severity": "important", "category": "correctness", "title": "x", "path": "a.py",
               "line": 3}
    case = {"ac": "demo:AC-1", "case": "opens", "route": "/x", "verdict": "PASS", "expected": "e", "actual": "a",
            "evidence": ["run-1/AC-1.png"]}
    return {
        "plan": {"schema": "daedalus.plan/1", "slug": "demo", "workflow": {"type": "feature", "tier": "standard"},
                 "ac": {"format": "bullets", "items": [{"id": "AC-1", "text": "It works."}]},
                 "layers": [{"layer": "lib", "roots": ["."], "packs": ["python"], "tasks": [task]}],
                 "files": {"create": [{"path": "a.py"}], "modify": [], "delete": []},
                 "manual_qa": {"applicable": False, "reason": "no UI", "cases": []}},
        "task": dict(task, schema="daedalus.task/1"),
        "handoff": {"schema": "daedalus.handoff/1", "layer": "lib", "status": "complete",
                    "files_changed": [{"path": "a.py", "summary": "new"}], "ac_done": ["demo:AC-1"], "ac_deferred": [],
                    "ac_covered": [{"ac": "demo:AC-1", "tests": ["t.py::test_a"]}],
                    "commands_run": [{"command": "pytest", "status": "pass"}]},
        "test-report": {"schema": "daedalus.test-report/1", "verdict": "pass",
                        "roots": [{"path": ".", "commands": [{"name": "test", "status": "pass", "exit": 0}]}],
                        "failures": [], "ac_coverage": [{"ac": "demo:AC-1", "tests": ["t"], "status": "covered"}],
                        "tests_written": ["t.py"]},
        "review-findings": {"schema": "daedalus.review-findings/1", "stacks": ["python"], "findings": [finding]},
        "review": {"schema": "daedalus.review/1", "review_id": "r1", "repo": "o/r", "branch": "b", "head_sha": "abc",
                   "base_ref": "main", "base_sha": "def", "merge_base": "def", "scope": "working-tree",
                   "source_fingerprint": fingerprint,
                   "claim": {"stacks": ["python"], "findings": [finding]}, "body_path": "docs/reviews/r.md",
                   "body_sha256": SHA},
        "qa-cases": {"schema": "daedalus.qa-cases/1", "cases": [case]},
        "qa": {"schema": "daedalus.qa/1", "slug": "demo", "run": 1, "commit": "abc", "dirty": False,
               "source_fingerprint": fingerprint, "ts": "2026-12-01T10:00:00Z", "base_url_kind": "local",
               "auth_mode": "none", "design_reference": None, "verdict": "PASS", "cases": [case]},
        "evidence": {"schema": "daedalus.evidence/1", "evidence_id": "ev-20261201T100000Z-1a2b3c4d", "class": "claim",
                     "kind": "review", "run_id": "r", "step_id": "review", "attempt": 1, "base_revision": "abc",
                     "head_sha": "abc", "source_fingerprint": fingerprint,
                     "digests": {"plan": SHA, "policy": None, "commands": SHA, "input": None, "test_def": None},
                     "daedalus_version": "0.4.0", "toolchain": {}, "enforcement": "absent",
                     "result": {"status": "pass", "exit": None, "summary": {}}, "ts": "2026-12-01T10:00:00Z",
                     "legacy": False},
        "policy": {"schema": "daedalus.policy/1", "repo": "/r", "workspace": None, "sources": [], "values": {},
                   "provenance": {}, "ignored": [], "advisory": [], "warnings": [], "policy_digest": SHA},
        "trust": {"schema": "daedalus.trust/1", "repos": {SHA: {"remote": None, "root": "/r", "commands": {
            "profile:.:test": {"digest": SHA_B, "trusted_at": "2026-12-01T10:00:00Z"}}}}},
        "gate": {"schema": "daedalus.gate/1", "head_sha": "abc", "mode": "advisory", "verdict": "pass",
                 "checks": [{"name": "checks", "status": "pass"}], "ts": "2026-12-01T10:00:00Z"},
        "waiver": {"schema": "daedalus.waiver/1", "finding_id": "f-1", "finding_fp": "fp", "source_digest": SHA,
                   "ac": "demo:AC-1", "reason": "r", "approver": "a", "scope": "s", "expires": "2027-01-01T00:00:00Z"},
        "escalation": {"schema": "daedalus.escalation/1", "run_id": "r", "rounds": 3, "attempts": 2,
                       "unresolved": [{"fp": "fp"}], "options": ["stop"], "decision_needed": "which way",
                       "ts": "2026-12-01T10:00:00Z"},
        "capability": {"schema": "daedalus.capability/1", "role": "argus", "fs": {"read": ["**"], "write": []},
                       "commands": [], "tools": ["Read"], "outputs": ["daedalus.review-findings/1"]},
        "context": {"schema": "daedalus.context/1", "step_id": "code", "role": "implementer",
                    "sources": [{"path": "docs/plans/demo.md", "reason": "plan", "required": True}]},
    }[kind]


class ShippedSchemas(TempCase):
    # P1c registers run-manifest / run-state / event / usage beside the P1b SHIPPED_KINDS list.
    RUN_KINDS = ("run-manifest", "run-state", "event", "usage")

    def test_U_artifacts_schemas_01_every_kind_has_a_subset_schema_with_its_const(self) -> None:
        expected = sorted(f"{k}.schema.json" for k in artifacts.SHIPPED_KINDS + self.RUN_KINDS)
        self.assertEqual(sorted(p.name for p in SCHEMAS.glob("*.schema.json")), expected)
        self.assertEqual(len(artifacts.SHIPPED_KINDS), 16)
        from lib import runtime as runtime_lib
        runtime_lib.ensure_run_kinds()
        for kind in list(artifacts.SHIPPED_KINDS) + list(self.RUN_KINDS):
            loaded = schemalib.load(SCHEMAS / f"{kind}.schema.json")
            const = loaded.document["properties"]["schema"]["const"]
            self.assertEqual(const, f"daedalus.{kind}/1")
            self.assertEqual(loaded.document["$id"], const)
            self.assertEqual(artifacts.current_major(kind), 1)
            self.assertEqual(artifacts.parse_schema_id(const), (kind, 1))
            if kind != "task":
                self.assertIn("schema", loaded.document["required"], kind)
        self.assertEqual(artifacts.schema_dir(), SCHEMAS)

    def test_U_artifacts_schemas_02_a_valid_instance_validates_and_loads(self) -> None:
        for kind in artifacts.SHIPPED_KINDS:
            instance = sample(kind)
            self.assertEqual(artifacts.check_obj(instance, kind), [], kind)
            artifacts.validate_obj(instance, kind)
            self.assertEqual(artifacts.load(self.write_json(f"{kind}.json", instance)), instance)
        # the plan's embedded task shape is the standalone task shape
        plan = schemalib.load(SCHEMAS / "plan.schema.json").document["definitions"]["task"]
        task = schemalib.load(SCHEMAS / "task.schema.json").document
        self.assertEqual(plan["properties"], task["properties"])
        self.assertEqual(plan["required"], task["required"])

    def test_U_artifacts_schemas_03_invalid_instances_are_rejected_with_pointers(self) -> None:
        for kind in artifacts.SHIPPED_KINDS:
            good = sample(kind)
            self.assertTrue(artifacts.check_obj(dict(good, surprise=1), kind), f"{kind}: extra property")
            for required in schemalib.load(SCHEMAS / f"{kind}.schema.json").document["required"]:
                broken = {k: v for k, v in good.items() if k != required}
                found = artifacts.check_obj(broken, kind)
                self.assertTrue(found, f"{kind}: missing {required}")
                self.assertIn(f"missing required '{required}'", found[0]["message"])
            wrong = dict(good, schema=f"daedalus.{kind}/9")
            self.assertTrue(artifacts.check_obj(wrong, kind), f"{kind}: wrong schema const")
        qualified = sample("handoff")
        qualified["ac_done"] = ["AC-1"]  # a bare id (PF-7)
        self.assertEqual(artifacts.check_obj(qualified, "handoff")[0]["pointer"], "/ac_done/0")
        report = sample("test-report")
        report["ac_coverage"][0]["ac"] = "AC-1"
        self.assertEqual(artifacts.check_obj(report, "test-report")[0]["pointer"], "/ac_coverage/0/ac")
        report = sample("test-report")
        report["verdict"] = "ok"
        self.assertEqual(artifacts.check_obj(report, "test-report")[0]["pointer"], "/verdict")
        evidence = sample("evidence")
        evidence["digests"]["plan"] = "sha256:short"
        self.assertEqual(artifacts.check_obj(evidence, "evidence")[0]["pointer"], "/digests/plan")
        evidence = sample("evidence")
        evidence["class"] = "trusted"
        self.assertEqual(artifacts.check_obj(evidence, "evidence")[0]["pointer"], "/class")
        with self.assertRaises(ArtifactError) as caught:
            artifacts.validate_obj({"schema": "daedalus.qa/1"}, "qa")
        self.assertEqual(caught.exception.code, "E_ARTIFACT_INVALID")
        self.assertTrue(caught.exception.errors)
        self.assertEqual(sorted(caught.exception.as_dict()), ["code", "errors", "fix", "message"])
        with self.assertRaises(ArtifactError) as caught:
            artifacts.validate_obj({}, "nokind")
        self.assertEqual(caught.exception.code, "E_ARTIFACT_KIND")

    def test_U_artifacts_schemas_04_the_policy_and_trust_contracts_match_what_p1a_writes(self) -> None:
        home = self.tmp / "home"
        home.mkdir(mode=0o700)
        repo = self.tmp / "repo"
        (repo / ".workflow").mkdir(parents=True)
        (repo / ".workflow" / "profile.json").write_text(json.dumps(
            {"schema": 1, "roots": [{"path": ".", "commands": {"dev": {"cmd": "make dev", "source": "/setup",
                                                                      "confidence": "user"}}}]}))
        env = {"DAEDALUS_HOME": str(home), "HOME": str(self.tmp / "fake-home"), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull}
        resolved = json.loads(self.run_py(WORKFLOW, "config", "resolve", "--json", "--repo", str(repo), env=env).stdout)
        self.assertEqual(artifacts.check_obj(resolved, "policy"), [])
        self.assertEqual(resolved["schema"], "daedalus.policy/1")
        self.run_py(WORKFLOW, "trust", "record", "--repo", str(repo), "--root", ".", "--name", "dev", env=env)
        store = home / ".workflow" / "trust.json"
        self.assertEqual(artifacts.load(store, "trust")["schema"], "daedalus.trust/1")
        self.assertEqual(artifacts.check_obj(json.loads(store.read_text()), "trust"), [])
        # the real policy digest and the artifacts' canonical form agree (P1a plan 3.6; the P1c cross-check)
        self.assertEqual(wfconfig.canonical_bytes({"b": [1, "é"], "a": None}),
                         artifacts.canonical_bytes({"b": [1, "é"], "a": None}))


# ---------------------------------------------------------------- AC-4: canonical JSON and digests

class Canonical(unittest.TestCase):
    def test_U_artifacts_canonical_01_keys_sort_and_nesting_is_stable(self) -> None:
        self.assertEqual(artifacts.canonical_bytes({"b": 1, "a": {"d": [3, 1], "c": None}}),
                         b'{"a":{"c":null,"d":[3,1]},"b":1}')
        self.assertEqual(artifacts.canonical_bytes({"b": 1, "a": 2}), artifacts.canonical_bytes({"a": 2, "b": 1}))
        self.assertNotEqual(artifacts.canonical_bytes([1, 2]), artifacts.canonical_bytes([2, 1]))  # arrays keep order
        self.assertEqual(artifacts.canonical_bytes({"B": 1, "a": 2, "_": 3, "Z": 4}), b'{"B":1,"Z":4,"_":3,"a":2}')

    def test_U_artifacts_canonical_02_separators_are_compact_with_no_whitespace(self) -> None:
        raw = artifacts.canonical_bytes({"k": [1, {"x": True}], "s": "a b"})
        self.assertEqual(raw, b'{"k":[1,{"x":true}],"s":"a b"}')
        self.assertNotIn(b", ", raw)
        self.assertNotIn(b": ", raw)
        self.assertNotIn(b"\n", raw)
        self.assertEqual(artifacts.canonical_bytes({}), b"{}")
        self.assertEqual(artifacts.canonical_bytes([]), b"[]")
        self.assertEqual(artifacts.canonical_bytes("x"), b'"x"')

    def test_U_artifacts_canonical_03_nan_and_infinity_are_refused(self) -> None:
        for value in (math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                artifacts.canonical_bytes({"n": value})
            with self.assertRaises(ValueError):
                artifacts.digest([value])

    def test_U_artifacts_canonical_04_non_ascii_is_utf8_and_never_normalized(self) -> None:
        raw = artifacts.canonical_bytes({"é": "日本語 \U0001F4A9"})
        self.assertEqual(raw, '{"é":"日本語 \U0001F4A9"}'.encode("utf-8"))
        self.assertNotIn(b"\\u", raw)  # not ASCII-escaped
        composed, decomposed = "\u00e9", "e\u0301"
        self.assertNotEqual(unicodedata.normalize("NFC", decomposed), decomposed)
        self.assertNotEqual(artifacts.canonical_bytes(composed), artifacts.canonical_bytes(decomposed))
        self.assertNotEqual(artifacts.digest(composed), artifacts.digest(decomposed))
        self.assertEqual(artifacts.canonical_bytes("a\nb\t\"c\"\\"), b'"a\\nb\\t\\"c\\"\\\\"')
        self.assertEqual(artifacts.canonical_bytes("\x00\x1f"), b'"\\u0000\\u001f"')

    def test_U_artifacts_canonical_05_numbers_use_python_shortest_round_trip(self) -> None:
        self.assertEqual(artifacts.canonical_bytes([1, -3, 0, 10 ** 20]), b"[1,-3,0,100000000000000000000]")
        self.assertEqual(artifacts.canonical_bytes([0.1, 1.5, 1.0, 2.5e-7, 1e21]), b"[0.1,1.5,1.0,2.5e-07,1e+21]")
        self.assertEqual(artifacts.canonical_bytes([True, False, None]), b"[true,false,null]")
        self.assertNotEqual(artifacts.canonical_bytes(1), artifacts.canonical_bytes(True))
        self.assertNotEqual(artifacts.digest({"n": 1}), artifacts.digest({"n": 1.0}))  # digested kinds use integers
        for value in (0.1, 1 / 3, 123456789.123456789, 5e-324, 1.7976931348623157e308):
            self.assertEqual(json.loads(artifacts.canonical_bytes(value)), value)

    def test_U_artifacts_canonical_06_digest_is_sha256_of_the_canonical_bytes_and_stable(self) -> None:
        self.assertEqual(artifacts.digest({}), "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a")
        obj = {"b": [1, 2], "a": {"x": "é"}}
        expected = "sha256:" + hashlib.sha256(b'{"a":{"x":"\xc3\xa9"},"b":[1,2]}').hexdigest()
        self.assertEqual(artifacts.digest(obj), expected)
        self.assertEqual(artifacts.digest(obj), artifacts.digest(copy.deepcopy(obj)))
        self.assertEqual(artifacts.digest({"a": {"x": "é"}, "b": [1, 2]}), expected)  # key order is irrelevant
        self.assertRegex(artifacts.digest([]), r"^sha256:[0-9a-f]{64}$")
        self.assertNotEqual(artifacts.digest({"a": 1}), artifacts.digest({"a": 2}))
        self.assertEqual(artifacts.digest_bytes(b"x"), "sha256:" + hashlib.sha256(b"x").hexdigest())
        # P1a's own serializer must produce the same bytes (the plan 3.6 cross-check)
        for value in ({"schema": "daedalus.policy-digest/1", "values": {"guard.mode": "enforce", "n": 3}}, [None, "é", 1]):
            self.assertEqual(wfconfig.canonical_bytes(value), artifacts.canonical_bytes(value))


# ---------------------------------------------------------------- T1: frozen interfaces and the dispatcher

class Interfaces(TempCase):
    EXPECTED = {
        ("schema", "load"): ["path"], ("schema", "validate"): ["instance", "schema"],
        ("schema", "compile_schema"): ["document", "source"],
        ("artifacts", "load"): ["path", "kind"], ("artifacts", "validate_obj"): ["obj", "kind", "major", "context"],
        ("artifacts", "register_kind"): ["kind", "major", "schema_path", "renderer"],
        ("artifacts", "schema_dir"): ["scripts_dir"], ("artifacts", "canonical_bytes"): ["obj"],
        ("artifacts", "digest"): ["obj"], ("artifacts", "extract"): ["text", "kind", "context"],
        ("artifacts", "qualify_ac"): ["slug", "ac_id"], ("artifacts", "load_plan"): ["md_path"],
        ("artifacts", "check_plan"): ["md_path"], ("artifacts", "render"): ["obj"],
        ("artifacts", "write_report"): ["obj", "json_path", "md_path"],
        ("fingerprint", "source"): ["repo", "roots", "rev", "extra_exclusions"],
        ("fingerprint", "diff_entries"): ["a", "b"], ("fingerprint", "paths_digest"): ["repo", "paths"],
        ("evidence", "write_claim"): ["run_dir", "fields"], ("evidence", "write_human"): ["run_dir", "fields"],
        ("evidence", "freshness"): ["record", "current"], ("evidence", "load_all"): ["run_dir"],
        ("migrate", "register"): ["kind", "from_major", "fn"], ("migrate", "compat"): ["kind", "major"],
        ("migrate", "migrate_file"): ["path", "dry_run"],
        ("gitutil", "run"): ["repo", "args"], ("gitutil", "toplevel"): ["path"],
        ("gitutil", "ensure_ignored"): ["repo", "entries"],
    }

    def test_U_artifacts_interface_01_the_plan_3_11_signatures_are_frozen(self) -> None:
        import importlib
        for (module_name, function), params in self.EXPECTED.items():
            module = importlib.import_module(f"lib.{module_name}")
            actual = list(inspect.signature(getattr(module, function)).parameters)
            self.assertEqual(actual, params, f"{module_name}.{function}")
        from lib import version
        self.assertEqual(version.DAEDALUS_VERSION, "0.5.0")
        self.assertEqual(artifacts.qualify_ac("user-profile", "AC-3"), "user-profile:AC-3")
        self.assertEqual(artifacts.qualify_ac("user-profile-rework-1", 2), "user-profile-rework-1:AC-2")
        for bad in (("Bad Slug", "AC-1"), ("ok", "ac1"), ("ok", "AC-x"), ("", "AC-1")):
            with self.assertRaises(ArtifactError):
                artifacts.qualify_ac(*bad)
        # chunk 2 filled these in: they now fail with the library's own errors, not NotImplementedError
        for function, args in ((artifacts.render, ({},)), (artifacts.extract, ("", "handoff")),
                               (artifacts.load_plan, ("x.md",)), (artifacts.check_plan, ("x.md",))):
            with self.assertRaises(ArtifactError):
                function(*args)

    def test_U_artifacts_cli_01_validate_and_digest(self) -> None:
        path = self.write_json("handoff.json", sample("handoff"))
        done = self.run_py(ARTIFACTS_CLI, "validate", str(path))
        self.assertEqual(json.loads(done.stdout), {"ok": True, "kind": "handoff", "major": 1,
                                                   "digest": artifacts.digest(sample("handoff"))})
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "validate", str(path), "--kind", "handoff").returncode, 0)
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "digest", str(path)).stdout.strip(), artifacts.digest(sample("handoff")))

    def test_U_artifacts_cli_02_exit_codes_and_error_shape(self) -> None:
        invalid = self.write_json("bad.json", {"schema": "daedalus.handoff/1"})
        failed = self.run_py(ARTIFACTS_CLI, "validate", str(invalid), expect=3)
        error = json.loads(failed.stdout)["error"]
        self.assertEqual((error["code"], bool(error["fix"]), bool(error["errors"])), ("E_ARTIFACT_INVALID", True, True))
        self.assertIn("error: E_ARTIFACT_INVALID", failed.stderr)
        self.assertEqual(json.loads(self.run_py(ARTIFACTS_CLI, "validate", str(self.tmp / "nope.json"), expect=4).stdout)
                         ["error"]["code"], "E_ARTIFACT_READ")
        wrong = self.run_py(ARTIFACTS_CLI, "validate", str(self.write_json("h.json", sample("handoff"))), "--kind", "plan",
                            expect=3)
        self.assertEqual(json.loads(wrong.stdout)["error"]["code"], "E_ARTIFACT_KIND")
        newer = self.write_json("newer.json", {"schema": "daedalus.handoff/2"})
        self.assertEqual(json.loads(self.run_py(ARTIFACTS_CLI, "validate", str(newer), expect=3).stdout)
                         ["error"]["code"], "E_SCHEMA_VERSION")
        self.assertEqual(self.run_py(ARTIFACTS_CLI, expect=2).returncode, 2)
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "validate", expect=2).returncode, 2)
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "bogus", expect=2).returncode, 2)
        self.assertEqual(json.loads(self.run_py(ARTIFACTS_CLI, "validate", expect=2).stdout)["error"]["code"], "E_USAGE")

    def test_U_artifacts_cli_03_every_command_is_implemented_and_named_in_help(self) -> None:
        # chunk 3 implemented the four commands chunk 2 still reported as E_NOT_IMPLEMENTED
        for name in ("review-assemble", "qa-assemble", "migrate"):
            done = self.run_py(ARTIFACTS_CLI, name, expect=2)                           # required arguments are missing
            self.assertEqual(json.loads(done.stdout)["error"]["code"], "E_USAGE", name)
            self.assertNotIn("NOT_IMPLEMENTED", done.stdout + done.stderr)
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "fingerprint", "--anything", expect=2).returncode, 2)
        self.assertEqual(json.loads(self.run_py(ARTIFACTS_CLI, "fingerprint", "--repo", str(self.tmp), expect=4).stdout)["error"]["code"],
                         "E_FP_GIT")                                                    # a folder that isn't a repository
        text = self.run_py(ARTIFACTS_CLI, "--help").stdout
        for name in ("validate", "digest", "render", "check", "sync", "adopt", "extract", "review-assemble",
                     "qa-assemble", "fingerprint", "migrate"):
            self.assertIn(name, text)
        # the entry point puts only its own folder on sys.path (python3 -I): a module in the cwd can't shadow lib
        trap = self.tmp / "lib"
        trap.mkdir()
        (trap / "__init__.py").write_text("raise SystemExit('shadowed')\n")
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "digest", str(self.write_json("d.json", {})), cwd=self.tmp).returncode, 0)


# ---------------------------------------------------------------- chunk 2 (T6-T9): reports, role blocks, plans

from lib import migrate, planadopt, planmd  # noqa: E402

FIX = HUB / "scripts" / "fixtures" / "artifacts"


def fx(rel: str) -> str:
    return (FIX / rel).read_text(encoding="utf-8")


def outside_fences(text: str) -> List[str]:
    """The lines of a plan that are not inside a contract fence (markers included): the prose."""
    kept, inside = [], False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("<!-- daedalus:contract:"):
            inside = True
        if not inside:
            kept.append(line)
        if stripped.startswith("<!-- /daedalus:contract:"):
            inside = False
    return kept


def cli_json(result: subprocess.CompletedProcess) -> Dict[str, Any]:
    return json.loads(result.stdout)


class ReportCase(TempCase):
    def put_report(self, kind: str, folder: str = "docs/qa") -> Path:
        target = self.tmp / folder
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(str(FIX / "reports" / f"{kind}.json"), str(target / f"{kind}.json"))
        shutil.copy(str(FIX / "reports" / f"{kind}.md"), str(target / f"{kind}.md"))
        return target / f"{kind}.md"


class Renderers(ReportCase):
    def test_U_artifacts_render_01_each_kind_renders_with_both_markers_and_matches_the_golden_file(self) -> None:
        for kind in ("handoff", "test-report", "qa"):
            doc = json.loads(fx(f"reports/{kind}.json"))
            text = artifacts.render(doc)
            self.assertEqual(text, fx(f"reports/{kind}.md"), kind)
            lines = text.rstrip("\n").split("\n")
            self.assertEqual(lines[0], f"<!-- daedalus:json kind={kind} sha256={artifacts.digest(doc)} -->")
            body = "\n".join(lines[1:-1])
            self.assertEqual(lines[-1], "<!-- daedalus:render sha256=" + "sha256:" +
                             hashlib.sha256(body.encode("utf-8")).hexdigest() + " -->")
            self.assertEqual(artifacts.render(copy.deepcopy(doc)), text)  # deterministic
        qa = fx("reports/qa.md")
        for heading in ("# Manual QA: demo — run 2", "## Results", "## Cases", "## Mockup comparison", "## Rework items",
                        "## Blocked", "## Observations (not graded)"):
            self.assertIn(heading, qa)

    def test_U_artifacts_render_02_write_report_writes_both_files_and_check_passes(self) -> None:
        doc = json.loads(fx("reports/test-report.json"))
        json_path, md_path = self.tmp / "out" / "r.json", self.tmp / "out" / "r.md"
        artifacts.write_report(doc, json_path, md_path)
        self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), doc)
        self.assertEqual(md_path.read_text(encoding="utf-8"), artifacts.render(doc))
        done = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md_path)))
        self.assertEqual((done["ok"], done["kind"], done["digest"]), (True, "test-report", artifacts.digest(doc)))
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(json_path)))["kind"], "test-report")
        out = self.tmp / "cli.md"
        self.run_py(ARTIFACTS_CLI, "render", str(json_path), "--out", str(out))
        self.assertEqual(out.read_text(encoding="utf-8"), md_path.read_text(encoding="utf-8"))
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "render", str(json_path), "--stdout").stdout,
                         md_path.read_text(encoding="utf-8"))
        default = self.tmp / "out" / "r.md"
        default.unlink()
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "render", str(json_path)))["md"], str(default))
        self.assertTrue(default.is_file())

    def test_U_artifacts_render_03_a_changed_json_makes_the_report_stale(self) -> None:
        md = self.put_report("qa")
        data = json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))
        data["commit"] = "def5678"
        md.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8")
        failed = self.run_py(ARTIFACTS_CLI, "check", str(md), expect=3)
        self.assertEqual(cli_json(failed)["error"]["code"], "E_REPORT_STALE")
        self.assertIn("render", cli_json(failed)["error"]["fix"])
        other = self.tmp / "elsewhere.json"                      # --json points the check at another file
        other.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), "--json", str(other), expect=3))
                         ["error"]["code"], "E_REPORT_STALE")
        self.run_py(ARTIFACTS_CLI, "render", str(md.with_suffix(".json")))   # re-render clears it
        self.run_py(ARTIFACTS_CLI, "check", str(md))

    def test_U_artifacts_render_04_a_hand_edited_body_is_flagged_and_broken_markers_are_input_errors(self) -> None:
        md = self.put_report("qa")
        original = md.read_text(encoding="utf-8")
        md.write_text(original.replace("| demo:AC-1 | opens | PASS |", "| demo:AC-1 | opens | FAIL |"), encoding="utf-8")
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=3))["error"]["code"],
                         "E_REPORT_EDITED")
        # editing the body and forging the render marker's digest is still caught: the body isn't a fresh render
        lines = md.read_text(encoding="utf-8").rstrip("\n").split("\n")
        forged = "<!-- daedalus:render sha256=sha256:" + hashlib.sha256("\n".join(lines[1:-1]).encode()).hexdigest() + " -->"
        md.write_text("\n".join(lines[:-1] + [forged]) + "\n", encoding="utf-8")
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=3))["error"]["code"],
                         "E_REPORT_EDITED")
        md.write_text("\n".join(original.split("\n")[1:]), encoding="utf-8")        # first marker removed
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4))["error"]["code"],
                         "E_REPORT_MARKERS")
        md.write_text(original, encoding="utf-8")
        md.with_suffix(".json").unlink()
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4))["error"]["code"],
                         "E_ARTIFACT_READ")

    def test_U_artifacts_render_05_text_can_not_forge_markers_and_writes_are_both_or_neither(self) -> None:
        doc = json.loads(fx("reports/qa.json"))
        text = artifacts.render(doc)
        self.assertEqual(text.count("<!-- daedalus:"), 2)                 # the injected `<!-- shown -->` is escaped
        self.assertIn("&lt;!-- shown --&gt;", text)
        # a failing second write leaves the first file as it was, and creates nothing
        blocker = self.tmp / "afile"
        blocker.write_text("x", encoding="utf-8")
        json_path = self.tmp / "keep.json"
        json_path.write_text('{"old": true}', encoding="utf-8")
        with self.assertRaises(ArtifactError) as caught:
            artifacts.write_report(doc, json_path, blocker / "r.md")
        self.assertEqual(caught.exception.code, "E_ARTIFACT_WRITE")
        self.assertEqual(json_path.read_text(encoding="utf-8"), '{"old": true}')
        fresh = self.tmp / "new.json"
        with self.assertRaises(ArtifactError):
            artifacts.write_report(doc, fresh, blocker / "r.md")
        self.assertFalse(fresh.exists())
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp")], [])
        # invalid objects and kinds without a renderer are refused
        with self.assertRaises(ArtifactError) as bad:
            artifacts.render(dict(doc, verdict="MAYBE"))
        self.assertEqual(bad.exception.code, "E_ARTIFACT_INVALID")
        with self.assertRaises(ArtifactError) as plain:
            artifacts.render(sample("plan"))
        self.assertEqual(plain.exception.code, "E_ARTIFACT_KIND")
        self.assertIn("handoff", plain.exception.fix)


class ReviewCheck(TempCase):
    BODY = ("## Argus review\n\nVerdict.\n\n**Done well:** x\n\n"
            "**1. [important · correctness] A consequence**\nParagraph.\n- Fix: f\n- Where: `a.py:3`\n"
            "<!-- argus-finding:abc1234-1 -->\n\n"
            "**2. [consider · pattern_fit] Another**\nParagraph.\n- Fix: f\n- Where: `b.py:1`\n"
            "<!-- argus-finding:abc1234-2 -->\n\n<!-- argus-review:o/r@b:abc -->\n")

    def assemble(self, body: Optional[str] = None, severities: Tuple[str, str] = ("important", "consider")) -> Path:
        body = self.BODY if body is None else body
        folder = self.tmp / "docs" / "reviews"
        folder.mkdir(parents=True)
        (folder / "r.md").write_bytes(self.BODY.encode("utf-8") if body is None else body.encode("utf-8"))
        review = sample("review")
        review["body_path"] = "docs/reviews/r.md"
        review["body_sha256"] = artifacts.digest_bytes(body.encode("utf-8"))
        findings = [{"id": "abc1234-1", "severity": severities[0], "category": "correctness", "title": "A consequence"},
                    {"id": "abc1234-2", "severity": severities[1], "category": "pattern_fit", "title": "Another"}]
        review["claim"] = {"stacks": ["python"], "findings": findings}
        (folder / "r.json").write_text(json.dumps(review), encoding="utf-8")
        return folder / "r.json"

    def test_U_review_check_01_matching_ids_and_severities_pass_from_either_file(self) -> None:
        js = self.assemble()
        done = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(js)))
        self.assertEqual((done["ok"], done["kind"], done["findings"]), (True, "review", 2))
        self.assertTrue(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(js.with_suffix(".md"))))["ok"])
        clean = self.BODY.split("**1. [")[0] + "No material findings.\n<!-- argus-review:o/r@b:abc -->\n"
        review = json.loads(js.read_text(encoding="utf-8"))
        review["claim"]["findings"] = []
        review["body_sha256"] = artifacts.digest_bytes(clean.encode("utf-8"))
        js.with_suffix(".md").write_text(clean, encoding="utf-8")
        js.write_text(json.dumps(review), encoding="utf-8")
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(js)))["findings"], 0)

    def test_U_review_check_02_a_difference_in_id_or_severity_is_listed(self) -> None:
        js = self.assemble(severities=("critical", "consider"))
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(js), expect=3))["error"]
        self.assertEqual(failed["code"], "E_REVIEW_DISAGREES")
        self.assertIn("abc1234-1 is critical in the JSON but important in the body",
                      " ".join(e["message"] for e in failed["errors"]))
        extra = self.BODY.replace("<!-- argus-finding:abc1234-2 -->", "<!-- argus-finding:abc1234-9 -->")
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(self.assemble_again(extra)), expect=3))["error"]
        text = " ".join(e["message"] for e in failed["errors"])
        self.assertIn("abc1234-2 is in the JSON but not in the body", text)
        self.assertIn("abc1234-9 is in the body but not in the JSON", text)
        nomark = self.BODY.replace("<!-- argus-finding:abc1234-1 -->\n", "")
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(self.assemble_again(nomark)), expect=3))["error"]
        self.assertIn("has no <!-- argus-finding", " ".join(e["message"] for e in failed["errors"]))

    def assemble_again(self, body: str) -> Path:
        shutil.rmtree(str(self.tmp / "docs"))
        return self.assemble(body)

    def test_U_review_check_03_an_edited_body_fails_the_digest(self) -> None:
        js = self.assemble()
        js.with_suffix(".md").write_text(self.BODY + "\nA late addition.\n", encoding="utf-8")
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(js), expect=3))["error"]
        self.assertEqual(failed["code"], "E_REPORT_EDITED")
        self.assertIn("body_sha256", failed["message"])


# ---------------------------------------------------------------- AC-5: role blocks

def block(obj: Any, info: str = "json") -> str:
    return f"```{info}\n{json.dumps(obj)}\n```"


def reply(*blocks: str) -> str:
    return "Done. Notes first.\n\n" + "\n\nand some prose in between\n\n".join(blocks) + "\n\nTrailing prose.\n"


def command(name: str, status: str, exit_code: Optional[int] = 0) -> Dict[str, Any]:
    return {"name": name, "status": status, "exit": exit_code, "summary": ""}


def test_report(commands: List[Dict[str, Any]], failures: Optional[List[Dict[str, Any]]] = None,
                verdict: str = "pass", root: str = ".") -> Dict[str, Any]:
    return {"schema": "daedalus.test-report/1", "verdict": verdict, "roots": [{"path": root, "commands": commands}],
            "failures": failures or [], "ac_coverage": [{"ac": "demo:AC-1", "tests": ["t"], "status": "covered"}],
            "tests_written": []}


def failure(command_name: str = "test", pre_existing: bool = False) -> Dict[str, Any]:
    return {"id": "tests/test_a.py::test_x", "command": command_name, "pre_existing": pre_existing, "evidence": None}


class Extract(TempCase):
    def messages(self, text: str, kind: str, context: Optional[Dict[str, Any]] = None) -> List[str]:
        with self.assertRaises(artifacts.RoleOutputError) as caught:
            artifacts.extract(text, kind, context)
        self.assertEqual(caught.exception.code, "E_ROLE_OUTPUT_INVALID")
        return [caught.exception.message] + caught.exception.messages

    def test_U_artifacts_extract_01_the_last_matching_block_wins(self) -> None:
        first = dict(sample("handoff"), status="blocked")
        second = dict(sample("handoff"), status="complete")
        got = artifacts.extract(reply(block(first), block(second)), "handoff")
        self.assertEqual(got["status"], "complete")
        self.assertEqual(artifacts.extract(reply(block(first), "```python\nprint(1)\n```"), "handoff")["status"], "blocked")
        self.assertEqual(artifacts.extract("~~~json\n" + json.dumps(second) + "\n~~~\n", "handoff")["status"], "complete")
        self.assertEqual(artifacts.extract(reply(block(second, "json title=x")), "handoff")["status"], "complete")

    def test_U_artifacts_extract_02_a_block_of_another_kind_or_an_unsupported_major_is_not_accepted(self) -> None:
        only_report = reply(block(sample("test-report")))
        found = self.messages(only_report, "handoff")
        self.assertIn("no fenced json block", found[0])
        self.assertIn("daedalus.test-report/1", found[0])
        # another kind after the right one doesn't hide it
        both = reply(block(sample("handoff")), block(sample("test-report")))
        self.assertEqual(artifacts.extract(both, "handoff")["schema"], "daedalus.handoff/1")
        future = reply(block(dict(sample("handoff"), schema="daedalus.handoff/2")))
        self.assertIn("daedalus.handoff/2", self.messages(future, "handoff")[0])
        with self.assertRaises(ArtifactError) as unknown:
            artifacts.extract(reply(block(sample("handoff"))), "nonsense")
        self.assertEqual(unknown.exception.code, "E_ARTIFACT_KIND")

    def test_U_artifacts_extract_03_invalid_json_in_the_intended_block_is_an_error(self) -> None:
        broken = '```json\n{"schema": "daedalus.handoff/1", "layer": "lib",}\n```'
        with self.assertRaises(artifacts.RoleOutputError) as caught:
            artifacts.extract(reply(broken), "handoff")
        self.assertIn("isn't valid JSON", str(caught.exception))
        self.assertIn("line", caught.exception.messages[0])
        nan = '```json\n{"schema": "daedalus.handoff/1", "x": NaN}\n```'
        self.assertIn("isn't valid JSON", self.messages(reply(nan), "handoff")[0])
        # an unrelated broken block is skipped; a good block after it is used
        self.assertEqual(artifacts.extract(reply("```json\n{oops\n```", block(sample("handoff"))), "handoff")["layer"], "lib")

    def test_U_artifacts_extract_04_every_schema_error_is_listed(self) -> None:
        bad = dict(sample("handoff"), status="done-ish")
        del bad["files_changed"]
        bad["ac_done"] = ["demo:AC-1", 3]
        messages = self.messages(reply(block(bad)), "handoff")
        text = " | ".join(messages)
        self.assertGreaterEqual(len(messages), 3, text)
        for needle in ("files_changed", "/status", "/ac_done"):
            self.assertIn(needle, text)

    def test_U_artifacts_extract_05_no_block_is_an_error_and_the_cli_exits_3(self) -> None:
        for text in ("just prose", reply("```python\nx = 1\n```"), "```json\n[1, 2]\n```", ""):
            self.assertIn("no fenced json block", self.messages(text, "handoff")[0])
        failed = self.run_py(ARTIFACTS_CLI, "extract", "--kind", "handoff", stdin="no block here", expect=3)
        error = cli_json(failed)["error"]
        self.assertEqual(error["code"], "E_ROLE_OUTPUT_INVALID")
        self.assertTrue(error["fix"] and error["errors"])
        good = self.run_py(ARTIFACTS_CLI, "extract", "--kind", "handoff", stdin=reply(block(sample("handoff"))))
        self.assertEqual(json.loads(good.stdout), sample("handoff"))
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "extract", expect=2).returncode, 2)

    def test_U_artifacts_extract_06_a_bare_ac_id_in_ac_coverage_is_rejected_by_the_pattern(self) -> None:
        bad = test_report([command("test", "pass")])
        bad["ac_coverage"][0]["ac"] = "AC-1"
        messages = self.messages(reply(block(bad)), "test-report")
        self.assertTrue(any("ac_coverage" in m and "pattern" in m for m in messages), messages)
        handoff = dict(sample("handoff"), ac_done=["AC-1"])
        self.assertTrue(any("ac_done" in m for m in self.messages(reply(block(handoff)), "handoff")))

    def test_U_artifacts_extract_07_verdict_pass_with_a_new_failure_is_rejected(self) -> None:
        bad = test_report([command("test", "fail", 1)], [failure()], verdict="pass")
        text = " ".join(self.messages(reply(block(bad)), "test-report"))
        self.assertIn('must be "fail"', text)
        good = test_report([command("test", "fail", 1)], [failure()], verdict="fail")
        self.assertEqual(artifacts.extract(reply(block(good)), "test-report")["verdict"], "fail")
        pre = test_report([command("test", "fail", 1)], [failure(pre_existing=True)], verdict="pass")
        self.assertEqual(artifacts.extract(reply(block(pre)), "test-report")["verdict"], "pass")

    def test_U_artifacts_extract_08_verdict_blocked_with_a_new_failure_is_rejected(self) -> None:
        bad = test_report([command("test", "fail", 1), command("lint", "blocked", None)], [failure()], verdict="blocked")
        self.assertIn('must be "fail"', " ".join(self.messages(reply(block(bad)), "test-report")))

    def test_U_artifacts_extract_09_verdict_pass_with_a_blocked_command_is_rejected(self) -> None:
        bad = test_report([command("test", "pass"), command("lint", "blocked", None)], verdict="pass")
        self.assertIn('must be "blocked"', " ".join(self.messages(reply(block(bad)), "test-report")))
        good = dict(bad, verdict="blocked")
        self.assertEqual(artifacts.extract(reply(block(good)), "test-report")["verdict"], "blocked")

    def test_U_artifacts_extract_10_a_failed_command_needs_a_failures_entry(self) -> None:
        bad = test_report([command("test", "fail", 1)], [], verdict="pass")
        self.assertIn("no failures[] entry names it", " ".join(self.messages(reply(block(bad)), "test-report")))
        named = test_report([command("test", "fail", 1)], [failure("test", pre_existing=True)], verdict="pass")
        self.assertEqual(artifacts.extract(reply(block(named)), "test-report")["verdict"], "pass")
        other = test_report([command("test", "fail", 1)], [failure("lint", pre_existing=True)], verdict="pass")
        self.assertIn("no failures[] entry names it", " ".join(self.messages(reply(block(other)), "test-report")))

    CTX = {"runnable": [".:test", ".:lint"], "untrusted": []}

    def test_U_artifacts_extract_11_a_runnable_command_reported_skipped_is_rejected(self) -> None:
        bad = test_report([command("test", "skipped", None), command("lint", "pass")])
        self.assertIn("runnable command .:test is reported skipped",
                      " ".join(self.messages(reply(block(bad)), "test-report", self.CTX)))
        blocked = test_report([command("test", "blocked", None), command("lint", "pass")], verdict="blocked")
        self.assertEqual(artifacts.extract(reply(block(blocked)), "test-report", self.CTX)["verdict"], "blocked")

    def test_U_artifacts_extract_12_a_command_in_neither_list_may_be_skipped(self) -> None:
        report = test_report([command("test", "pass"), command("lint", "pass"), command("typecheck", "skipped", None)])
        self.assertEqual(artifacts.extract(reply(block(report)), "test-report", self.CTX)["verdict"], "pass")
        self.assertEqual(artifacts.extract(reply(block(report)), "test-report")["verdict"], "pass")   # no context: no cross-check

    def test_U_artifacts_extract_13_an_untrusted_command_must_be_reported_blocked(self) -> None:
        ctx = {"runnable": [], "untrusted": [".:test"]}
        skipped = test_report([command("test", "skipped", None)])
        self.assertIn("untrusted command .:test is reported skipped",
                      " ".join(self.messages(reply(block(skipped)), "test-report", ctx)))
        passed = test_report([command("test", "pass")])
        self.assertIn("untrusted command .:test is reported pass",
                      " ".join(self.messages(reply(block(passed)), "test-report", ctx)))
        blocked = test_report([command("test", "blocked", None)], verdict="blocked")
        self.assertEqual(artifacts.extract(reply(block(blocked)), "test-report", ctx)["verdict"], "blocked")
        elsewhere = test_report([command("test", "pass")], root="web")       # keys carry the root
        self.assertIn("untrusted command .:test is missing",
                      " ".join(self.messages(reply(block(elsewhere)), "test-report", ctx)))

    def test_U_artifacts_extract_14_a_runnable_command_left_out_of_the_report_is_rejected(self) -> None:
        report = test_report([command("test", "pass")])
        self.assertIn("runnable command .:lint is missing from commands[]",
                      " ".join(self.messages(reply(block(report)), "test-report", self.CTX)))

    def test_U_artifacts_extract_15_commands_outside_the_check_set_never_affect_the_report(self) -> None:
        ctx = {"runnable": [".:test", ".:dev", ".:format"], "untrusted": [".:install"]}
        report = test_report([command("test", "pass")])
        self.assertEqual(artifacts.extract(reply(block(report)), "test-report", ctx)["verdict"], "pass")
        path = self.write_json("ctx.json", ctx)
        done = self.run_py(ARTIFACTS_CLI, "extract", "--kind", "test-report", "--context", str(path),
                           stdin=reply(block(report)))
        self.assertEqual(json.loads(done.stdout)["verdict"], "pass")
        self.assertEqual(artifacts.TEST_CHECK_COMMANDS, ("test", "lint", "typecheck"))
        bad = self.write_json("bad.json", [1])
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "extract", "--kind", "test-report", "--context", str(bad),
                                              stdin="x", expect=4))["error"]["code"], "E_ARTIFACT_READ")

    def test_U_artifacts_extract_16_a_trusted_safe_build_reported_skipped_is_rejected(self) -> None:
        ctx = {"runnable": [".:test", ".:build"], "untrusted": []}
        skipped = test_report([command("test", "pass"), command("build", "skipped", None)])
        self.assertIn("runnable command .:build is reported skipped",
                      " ".join(self.messages(reply(block(skipped)), "test-report", ctx)))
        ran = test_report([command("test", "pass"), command("build", "pass")])
        self.assertEqual(artifacts.extract(reply(block(ran)), "test-report", ctx)["verdict"], "pass")

    def test_U_artifacts_extract_17_an_unsafe_build_absent_from_the_report_is_accepted(self) -> None:
        ctx = {"runnable": [".:test"], "untrusted": [".:build"]}      # unsafe build: listed untrusted, outside the check
        report = test_report([command("test", "pass")])
        self.assertEqual(artifacts.extract(reply(block(report)), "test-report", ctx)["verdict"], "pass")
        needs = dict(ctx, ac=["demo:AC-1", "demo:AC-2"])
        self.assertIn("the brief named demo:AC-2", " ".join(self.messages(reply(block(report)), "test-report", needs)))


# ---------------------------------------------------------------- AC-8: plan grammar

MIN_PARTS = {"workflow": "- **Type:** feature", "ac": "- **AC-1.** One.", "tasks": "- [ ] **T1** Do it",
             "files": "**Modify**\n- `a.py`", "manual_qa": "- **Applicable:** no — none"}


def minimal(**override: Optional[str]) -> str:
    parts: Dict[str, Optional[str]] = dict(MIN_PARTS)
    parts.update(override)
    out = ["# Min", ""]
    for section in ("workflow", "ac"):
        if parts[section] is not None:
            out += [f"<!-- daedalus:contract:{section} -->", str(parts[section]), f"<!-- /daedalus:contract:{section} -->", ""]
    if parts["tasks"] is not None:
        out += ["<!-- daedalus:contract:tasks layer=lib roots=. packs=python -->", str(parts["tasks"]),
                "<!-- /daedalus:contract:tasks -->", ""]
    for section in ("files", "manual_qa"):
        if parts[section] is not None:
            out += [f"<!-- daedalus:contract:{section} -->", str(parts[section]), f"<!-- /daedalus:contract:{section} -->", ""]
    return "\n".join(out)


class PlanParse(TempCase):
    def parse(self, name: str) -> Dict[str, Any]:
        return planmd.parse(fx(f"plans/{name}.md"), name)

    def grammar_error(self, text: str) -> List[Dict[str, Any]]:
        with self.assertRaises(planmd.PlanGrammarError) as caught:
            planmd.parse(text, "min")
        return caught.exception.errors

    def test_U_plan_parse_01_workflow(self) -> None:
        plan = self.parse("fenced-table")
        self.assertEqual(plan["workflow"], {"type": "feature", "tier": "standard", "security": "none",
                                            "performance": "critical"})
        self.assertEqual(planmd.parse(minimal(), "min")["workflow"], {"type": "feature"})
        artifacts.validate_obj(plan, "plan")
        self.assertEqual((plan["schema"], plan["slug"]), ("daedalus.plan/1", "fenced-table"))
        self.assertNotIn("title", plan)

    def test_U_plan_parse_02_ac_bullets_with_continuation_lines(self) -> None:
        ac = self.parse("fenced-bullets")["ac"]
        self.assertEqual(ac["format"], "bullets")
        self.assertEqual(ac["items"][0], {"id": "AC-1", "text": "The first criterion\ncontinues on a second line."
                                                               "\n\nAnd after a blank line."})
        self.assertEqual(ac["items"][1], {"id": "AC-2", "text": "The second criterion."})

    def test_U_plan_parse_03_ac_table_keeps_extra_columns_br_and_escaped_pipes(self) -> None:
        ac = self.parse("fenced-table")["ac"]
        self.assertEqual(ac["format"], "table")
        self.assertEqual(ac["columns"], ["AC", "Criterion", "Verification"])
        self.assertEqual(ac["items"][0], {"id": "AC-1", "text": "The profile loads.\nIt shows the name.",
                                          "extra": {"Verification": "test_profile"}})
        self.assertEqual(ac["items"][1]["text"], "A duplicate name returns 409 (a literal | pipe).")

    def test_U_plan_parse_04_tasks_per_layer_with_attributes_and_fields(self) -> None:
        layers = self.parse("fenced-table")["layers"]
        self.assertEqual([(l["layer"], l["roots"], l["packs"]) for l in layers],
                         [("api", ["."], ["python"]), ("ui", ["web"], ["web-frontend", "ci-cd"])])
        first, second = layers[0]["tasks"]
        self.assertEqual(first, {"id": "T1", "layer": "api", "title": "Add the endpoint", "done": False,
                                 "files": ["app/api.py", "app/schemas.py"], "ac": ["AC-1", "AC-2"]})
        self.assertEqual((second["done"], second["depends_on"], second["writes"], second["files"], second["ac"]),
                         (True, ["T1"], ["tests/**"], [], []))
        self.assertEqual(planmd.parse(minimal(), "min")["layers"][0]["tasks"][0]["layer"], "lib")
        empty = minimal().replace("roots=. packs=python", "roots= packs=")
        self.assertEqual(planmd.parse(empty, "min")["layers"][0]["roots"], [])

    def test_U_plan_parse_05_files_labels_and_notes(self) -> None:
        files = self.parse("fenced-table")["files"]
        self.assertEqual(files["create"], [{"path": "app/api.py", "note": "the endpoint"}, {"path": "web/src/Profile.tsx"}])
        self.assertEqual(files["modify"], [{"path": "app/schemas.py"}])
        self.assertEqual(files["delete"], [{"path": "app/old.py", "note": "replaced"}])
        only = planmd.parse(minimal(), "min")["files"]
        self.assertEqual((only["create"], only["delete"]), ([], []))

    def test_U_plan_parse_06_manual_qa(self) -> None:
        qa = self.parse("fenced-table")["manual_qa"]
        self.assertEqual((qa["applicable"], qa["reason"], qa["base_url"]), (True, "the page is new", "http://localhost:5173"))
        self.assertEqual(qa["cases"][0], {"ac": "AC-1", "route": "/profile", "steps": "1. Open it", "expected": "The name shows",
                                          "mockup_state": "loaded"})
        self.assertNotIn("mockup_state", qa["cases"][1])
        none = planmd.parse(minimal(), "min")["manual_qa"]
        self.assertEqual(none, {"applicable": False, "reason": "none", "cases": []})

    def test_U_plan_parse_07_tdd_waivers_are_optional(self) -> None:
        self.assertEqual(self.parse("fenced-table")["tdd_waivers"],
                         [{"ac": "AC-2", "reason": "covered by the contract test only"}])
        self.assertNotIn("tdd_waivers", self.parse("fenced-bullets"))

    def test_U_plan_parse_08_prose_survives_byte_for_byte_including_line_endings(self) -> None:
        text = fx("plans/fenced-table.md")
        plan = planmd.parse(text, "x")
        plan["ac"]["items"][0]["text"] = "Changed text."
        plan["layers"][0]["tasks"][0]["title"] = "Renamed task"
        new, changed = planmd.write(text, plan)
        self.assertEqual(changed, ["ac", "tasks:api"])
        self.assertEqual(outside_fences(new), outside_fences(text))
        crlf = text.replace("\n", "\r\n")
        self.assertEqual(planmd.parse(crlf, "x"), planmd.parse(text, "x"))
        new_crlf, _ = planmd.write(crlf, plan)
        self.assertEqual(outside_fences(new_crlf), outside_fences(crlf))
        self.assertNotIn("\n", new_crlf.replace("\r\n", ""))                 # every line ending is still CRLF
        self.assertIn("Changed text.", new_crlf)
        # no trailing newline and no title: nothing is added or lost
        bare = minimal().rstrip("\n")
        self.assertEqual(planmd.write(bare, planmd.parse(bare, "min"))[0], bare)

    def test_U_plan_parse_09_invalid_grammar_inside_a_fence_names_the_line(self) -> None:
        cases = [
            ("workflow", "- **Type:** feature\n- Kind: x", "- Kind: x", "expected `- **Type"),
            ("workflow", "- **Tier:** auto", "<!-- daedalus:contract:workflow -->", "missing `- **Type"),
            ("ac", "- **AC-1.** One.\nstray text", "stray text", "expected `- **AC-<n>.**"),
            ("ac", "- **AC-1.** One.\n- **AC-1.** Again.", "- **AC-1.** Again.", "AC-1 appears twice"),
            ("ac", "| AC | Criterion |\n|---|---|\n| AC-1 | no bold |", "| AC-1 | no bold |", "must be `**AC-<n>**`"),
            ("tasks", "- [ ] **T1** Do it\n- [ ] no bold id", "- [ ] no bold id", "expected `- [ ] **<id>**"),
            ("tasks", "- [ ] **T1** Do it\n  - colour: red", "  - colour: red", "expected `- [ ] **<id>**"),
            ("tasks", "- [ ] **T1** Do it\n  - files: a.py", "  - files: a.py", "backticked paths"),
            ("tasks", "- [ ] **T1** Do it\n  - ac: first", "  - ac: first", "AC-<n> ids"),
            ("files", "**Modify**\n- `src/{a,b}.py`", "- `src/{a,b}.py`", "brace list"),
            ("files", "- `a.py`", "- `a.py`", "label line"),
            ("manual_qa", "- **Applicable:** maybe", "- **Applicable:** maybe", "expected `- **Applicable:**"),
            ("manual_qa", "- **Applicable:** yes\n\n| A | B |\n|---|---|", "| A | B |", "table header must be"),
        ]
        for section, content, offending, fragment in cases:
            text = minimal(**{section: content})
            line = text.split("\n").index(offending) + 1
            errors = self.grammar_error(text)
            hit = [e for e in errors if e["line"] == line]
            self.assertTrue(hit, f"{section}: {offending!r} line {line} not in {errors}")
            self.assertIn(fragment, hit[0]["message"], section)
            self.assertEqual(hit[0]["section"], section)
        waiver = minimal() + "\n<!-- daedalus:contract:tdd_waivers -->\n- not a waiver\n<!-- /daedalus:contract:tdd_waivers -->\n"
        self.assertIn("- AC-<n>: <reason>", self.grammar_error(waiver)[0]["message"])

    def test_U_plan_parse_10_broken_fence_structure_is_reported(self) -> None:
        def messages(text: str) -> str:
            return " | ".join(e["message"] for e in self.grammar_error(text))
        self.assertIn("never closed", messages(minimal().replace("<!-- /daedalus:contract:manual_qa -->", "")))
        self.assertIn("doesn't match", messages(minimal().replace("<!-- /daedalus:contract:ac -->", "<!-- /daedalus:contract:files -->", 1)))
        self.assertIn("opens inside", messages(minimal().replace("<!-- /daedalus:contract:ac -->",
                                                                  "<!-- daedalus:contract:files -->")))
        self.assertIn("unknown section `notes`", messages(minimal() + "<!-- daedalus:contract:notes -->\n<!-- /daedalus:contract:notes -->\n"))
        self.assertIn("malformed opening fence", messages(minimal().replace("contract:ac -->", "contract:ac extra words -->")))
        self.assertIn("`ac` fence appears twice", messages(minimal() + "\n<!-- daedalus:contract:ac -->\n- **AC-2.** Two.\n<!-- /daedalus:contract:ac -->\n"))
        self.assertIn("missing the `manual_qa` fence", messages(minimal(manual_qa=None)))
        self.assertIn("missing a `tasks` fence", messages(minimal(tasks=None)))
        dup = minimal() + "\n<!-- daedalus:contract:tasks layer=lib -->\n- [ ] **T2** Other\n<!-- /daedalus:contract:tasks -->\n"
        self.assertIn("layer `lib` has two `tasks` fences", messages(dup))
        other = minimal() + "\n<!-- daedalus:contract:tasks layer=ui -->\n- [ ] **T1** Same id\n<!-- /daedalus:contract:tasks -->\n"
        self.assertIn("task id T1 appears in layers", messages(other))
        noattr = minimal().replace("layer=lib ", "")
        self.assertIn("needs `layer=<name>`", messages(noattr))
        self.assertIn("unknown attribute `colour`", messages(minimal().replace("packs=python", "colour=red")))
        self.assertIn("no contract fences", messages("# Title\n\njust prose\n"))

    def test_U_plan_parse_11_marker_text_in_code_blocks_and_inline_prose_is_not_a_fence(self) -> None:
        example = ("# Doc\n\nWrite fences like this:\n\n```md\n<!-- daedalus:contract:ac -->\n- **AC-1.** x\n"
                   "<!-- /daedalus:contract:ac -->\n```\n\nInline `<!-- daedalus:contract:ac -->` is prose too.\n")
        self.assertFalse(planmd.has_fences(example))
        tilde = example.replace("```md", "~~~md").replace("```\n\nInline", "~~~\n\nInline")
        self.assertFalse(planmd.has_fences(tilde))
        self.assertTrue(planmd.has_fences(example + minimal()))
        plan = planmd.parse(example + minimal(), "doc")
        self.assertEqual(len(plan["ac"]["items"]), 1)
        self.assertEqual(plan["ac"]["items"][0]["text"], "One.")
        self.assertTrue(planmd.has_fences("<!-- daedalus:contract:ac -->\n"))          # a broken fence still counts

    def test_U_plan_parse_12_plan_digest_ignores_prose_and_follows_the_contract(self) -> None:
        path = self.tmp / "docs" / "plans" / "demo.md"
        path.parent.mkdir(parents=True)
        text = fx("plans/fenced-table.md")
        path.write_text(text, encoding="utf-8")
        plan, first = artifacts.load_plan(path)
        self.assertEqual(plan["slug"], "demo")
        edited = text.replace("# Demo profile page", "# A new title").replace("Prose after the last fence.", "Other prose.\n\nMore.")
        path.write_text(edited, encoding="utf-8")
        self.assertEqual(artifacts.load_plan(path)[1], first)
        path.write_text(text.replace("The profile loads.", "The profile renders."), encoding="utf-8")
        self.assertNotEqual(artifacts.load_plan(path)[1], first)
        self.assertEqual(first, artifacts.plan_digest(plan))
        self.assertEqual(first, artifacts.plan_digest(dict(plan, title="Anything")))
        self.assertEqual(artifacts.qualify_ac(plan["slug"], plan["ac"]["items"][0]["id"]), "demo:AC-1")

    def test_U_plan_parse_13_write_is_idempotent_and_rewrites_only_what_changed(self) -> None:
        for name in ("fenced-table", "fenced-bullets"):
            text = fx(f"plans/{name}.md")
            self.assertEqual(planmd.write(text, planmd.parse(text, name)), (text, []))
        text = fx("plans/fenced-table.md")
        plan = planmd.parse(text, "x")
        plan["layers"][1]["roots"] = ["web", "admin"]
        new, changed = planmd.write(text, plan)
        self.assertEqual(changed, ["tasks:ui"])
        self.assertIn("<!-- daedalus:contract:tasks layer=ui roots=web,admin packs=web-frontend,ci-cd -->", new)
        self.assertEqual(planmd.parse(new, "x"), plan)
        plan["files"]["modify"].append({"path": "z.py", "note": "added"})
        plan["manual_qa"]["base_url"] = "http://x"
        new, changed = planmd.write(text, plan)
        self.assertEqual(changed, ["tasks:ui", "files", "manual_qa"])
        self.assertEqual(planmd.parse(new, "x"), plan)
        # the JSON lists a layer the Markdown has no fence for, or lacks one the Markdown has
        extra = copy.deepcopy(plan)
        extra["layers"].append({"layer": "data", "roots": ["."], "packs": [], "tasks": []})
        with self.assertRaises(planmd.PlanGrammarError) as caught:
            planmd.write(text, extra)
        self.assertIn("layer `data` has no `tasks` fence", caught.exception.errors[0]["message"])
        short = copy.deepcopy(plan)
        short["layers"].pop()
        with self.assertRaises(planmd.PlanGrammarError) as caught:
            planmd.write(text, short)
        self.assertIn("the JSON has no layer `ui`", caught.exception.errors[0]["message"])

    def test_U_plan_parse_14_load_plan_refuses_legacy_and_schema_invalid_plans(self) -> None:
        path = self.tmp / "p.md"
        path.write_text(fx("plans/legacy-table.md"), encoding="utf-8")
        with self.assertRaises(ArtifactError) as legacy:
            artifacts.load_plan(path)
        self.assertEqual(legacy.exception.code, "E_PLAN_LEGACY")
        self.assertIn("adopt", legacy.exception.fix)
        path.write_text(fx("plans/fenced-table.md").replace("**Tier:** standard", "**Tier:** bogus"), encoding="utf-8")
        with self.assertRaises(ArtifactError) as invalid:
            artifacts.load_plan(path)
        self.assertEqual(invalid.exception.code, "E_PLAN_INVALID")
        self.assertIn("tier", " ".join(e["pointer"] for e in invalid.exception.errors))
        path.write_text(minimal().replace("- [ ] **T1** Do it", "- [ ] **T1** Do it\n  - ac: AC-1\n- [ ] **T1** Again"),
                        encoding="utf-8")
        with self.assertRaises(ArtifactError) as grammar:
            artifacts.load_plan(path)
        self.assertEqual(grammar.exception.code, "E_PLAN_INVALID")
        self.assertTrue(all(e["pointer"] for e in grammar.exception.errors))


# ---------------------------------------------------------------- AC-9: check and sync

class PlanFiles(TempCase):
    def put(self, name: str = "demo", fixture: str = "fenced-table", with_json: bool = True) -> Path:
        folder = self.tmp / "docs" / "plans"
        folder.mkdir(parents=True, exist_ok=True)
        md = folder / f"{name}.md"
        md.write_text(fx(f"plans/{fixture}.md"), encoding="utf-8")
        if with_json:
            md.with_suffix(".json").write_text(json.dumps(planmd.parse(md.read_text(encoding="utf-8"), name), indent=2),
                                               encoding="utf-8")
        return md

    def error_of(self, result: subprocess.CompletedProcess) -> Dict[str, Any]:
        return cli_json(result)["error"]


class PlanCheck(PlanFiles):
    def test_U_plan_check_01_fences_and_json_agree_exit_0(self) -> None:
        md = self.put()
        done = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md)))
        plan, digest_value = artifacts.load_plan(md)
        self.assertEqual(done, {"ok": True, "kind": "plan", "plan_digest": digest_value})
        self.assertEqual(artifacts.check_plan(md), artifacts.CheckResult("ok", []))
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md.with_suffix(".json"))))["kind"], "plan")

    def test_U_plan_check_02_an_edited_section_is_diverged_and_named_exit_3(self) -> None:
        md = self.put()
        md.write_text(md.read_text(encoding="utf-8").replace("The profile loads.", "The profile renders."), encoding="utf-8")
        error = self.error_of(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=3))
        self.assertEqual(error["code"], "E_ARTIFACT_DIVERGED")
        self.assertEqual([e["pointer"] for e in error["errors"]], ["ac"])
        self.assertIn("sync", error["fix"])
        md.write_text(md.read_text(encoding="utf-8").replace("Add the endpoint", "Add the route")
                      .replace("The name shows", "The name displays"), encoding="utf-8")
        self.assertEqual(artifacts.check_plan(md), artifacts.CheckResult("diverged", ["ac", "manual_qa", "tasks:api"]))

    def test_U_plan_check_03_invalid_fences_exit_4_with_lines(self) -> None:
        md = self.put()
        md.write_text(md.read_text(encoding="utf-8").replace("- [ ] **T3** Add the page", "- [ ] T3 Add the page"),
                      encoding="utf-8")
        error = self.error_of(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4))
        self.assertEqual(error["code"], "E_PLAN_INVALID")
        self.assertTrue(error["errors"][0]["pointer"].startswith("line "))
        self.assertEqual(artifacts.check_plan(md).status, "invalid")

    def test_U_plan_check_04_an_invalid_missing_or_unreadable_json_exits_4(self) -> None:
        md = self.put()
        js = md.with_suffix(".json")
        data = json.loads(js.read_text(encoding="utf-8"))
        data["workflow"]["tier"] = "bogus"
        js.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.error_of(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4))["code"], "E_PLAN_INVALID")
        js.write_text("{not json", encoding="utf-8")
        self.assertEqual(artifacts.check_plan(md).sections, ["json"])
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4).returncode, 4)
        js.unlink()
        error = self.error_of(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=4))
        self.assertIn("doesn't exist", json.dumps(error["errors"]))
        self.assertEqual(artifacts.check_plan(md), artifacts.CheckResult("invalid", ["json"]))

    def test_U_plan_check_05_a_plan_with_no_fences_is_legacy_exit_5(self) -> None:
        md = self.put(fixture="legacy-table", with_json=False)
        error = self.error_of(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=5))
        self.assertEqual(error["code"], "E_PLAN_LEGACY")
        self.assertIn("adopt", error["fix"])
        self.assertEqual(artifacts.check_plan(md), artifacts.CheckResult("legacy", []))
        plain = self.tmp / "notes.md"
        plain.write_text("# just notes\n", encoding="utf-8")
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "check", str(plain), expect=5).returncode, 5)

    def test_U_plan_check_06_sync_from_md_rewrites_the_json_and_prints_both_digests(self) -> None:
        md = self.put()
        md.write_text(md.read_text(encoding="utf-8").replace("The profile loads.", "The profile renders."), encoding="utf-8")
        old_json = md.with_suffix(".json").read_text(encoding="utf-8")
        done = cli_json(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "md"))
        self.assertNotEqual(done["old_plan_digest"], done["new_plan_digest"])
        self.assertEqual(done["new_plan_digest"], artifacts.load_plan(md)[1])
        self.assertEqual(done["from"], "md")
        self.run_py(ARTIFACTS_CLI, "check", str(md))
        backups = list((self.tmp / ".workflow" / "backups").glob("*/docs/plans/demo.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), old_json)
        self.assertIn("backups/", (self.tmp / ".workflow" / ".gitignore").read_text(encoding="utf-8"))
        self.assertEqual(done["backup"], str(backups[0].parents[2]))
        again = cli_json(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "md"))
        self.assertEqual(again["old_plan_digest"], again["new_plan_digest"])

    def test_U_plan_check_07_sync_from_json_rewrites_only_the_fenced_sections(self) -> None:
        md = self.put()
        original = md.read_text(encoding="utf-8")
        js = md.with_suffix(".json")
        data = json.loads(js.read_text(encoding="utf-8"))
        data["ac"]["items"][0]["text"] = "Brand new criterion."
        data["layers"][0]["tasks"][0]["title"] = "Add the route"
        js.write_text(json.dumps(data), encoding="utf-8")
        before = artifacts.plan_digest(planmd.parse(original, "demo"))
        done = cli_json(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "json"))
        self.assertEqual(done["changed"], ["ac", "tasks:api"])
        self.assertEqual((done["old_plan_digest"], done["new_plan_digest"]), (before, artifacts.plan_digest(data)))
        new = md.read_text(encoding="utf-8")
        self.assertEqual(outside_fences(new), outside_fences(original))
        self.assertIn("Brand new criterion.", new)
        self.run_py(ARTIFACTS_CLI, "check", str(md))
        saved = list((self.tmp / ".workflow" / "backups").glob("*/docs/plans/demo.md"))
        self.assertEqual(saved[0].read_text(encoding="utf-8"), original)
        quiet = cli_json(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "json"))
        self.assertEqual((quiet["changed"], quiet["backup"]), ([], None))

    def test_U_plan_check_08_sync_refusals(self) -> None:
        md = self.put()
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "sync", str(md), expect=2).returncode, 2)
        self.assertEqual(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "both", expect=2).returncode, 2)
        js = md.with_suffix(".json")
        data = json.loads(js.read_text(encoding="utf-8"))
        data["layers"].append({"layer": "data", "roots": ["."], "packs": [], "tasks": []})
        js.write_text(json.dumps(data), encoding="utf-8")
        failed = self.error_of(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "json", expect=4))
        self.assertEqual(failed["code"], "E_PLAN_INVALID")
        self.assertIn("layer `data`", json.dumps(failed["errors"]))
        data["layers"].pop()
        data["layers"][0]["tasks"][0]["title"] = "two\nlines"        # a value the grammar can't hold
        js.write_text(json.dumps(data), encoding="utf-8")
        failed = self.error_of(self.run_py(ARTIFACTS_CLI, "sync", str(md), "--from", "json", expect=3))
        self.assertEqual(failed["code"], "E_PLAN_SYNC")
        legacy = self.put("old", "legacy-table", with_json=False)
        self.assertEqual(self.error_of(self.run_py(ARTIFACTS_CLI, "sync", str(legacy), "--from", "md", expect=5))["code"],
                         "E_PLAN_LEGACY")


# ---------------------------------------------------------------- AC-10: adopting 0.4.0 plans

class PlanAdopt(PlanFiles):
    def legacy(self, fixture: str = "legacy-table", name: str = "old") -> Path:
        return self.put(name, fixture, with_json=False)

    def test_U_plan_adopt_01_a_dry_run_reports_and_writes_nothing(self) -> None:
        md = self.legacy()
        before = md.read_bytes()
        done = cli_json(self.run_py(ARTIFACTS_CLI, "adopt", str(md)))
        self.assertEqual((done["adopted"], done["dry_run"], done["wrote"], done["backup"]), (True, True, False, None))
        self.assertEqual((done["ac"], done["layers"], done["tasks"]), (2, ["lib"], 3))
        self.assertEqual(done["sections"], ["workflow", "ac", "tasks", "files", "manual_qa"])
        self.assertEqual(md.read_bytes(), before)
        self.assertFalse(md.with_suffix(".json").exists())
        self.assertFalse((self.tmp / ".workflow").exists())
        result = planadopt.adopt_text(before.decode("utf-8"), "old")
        self.assertEqual(done["plan_digest"], artifacts.plan_digest(result.plan))
        self.assertEqual(planmd.parse(result.text, "old"), result.plan)

    def test_U_plan_adopt_02_write_fences_the_plan_backs_it_up_and_the_check_passes(self) -> None:
        md = self.legacy()
        original = md.read_bytes()
        done = cli_json(self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write"))
        self.assertEqual((done["wrote"], done["dry_run"]), (True, False))
        backups = list((self.tmp / ".workflow" / "backups").glob("*/docs/plans/old.md"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertIn("backups/", (self.tmp / ".workflow" / ".gitignore").read_text(encoding="utf-8"))
        checked = cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md)))
        self.assertEqual(checked["plan_digest"], done["plan_digest"])
        plan = artifacts.load(md.with_suffix(".json"), "plan")
        self.assertEqual(plan["workflow"], {"type": "Infrastructure", "security": "critical", "performance": "none"})
        self.assertEqual([i["text"] for i in plan["ac"]["items"]], ["First criterion.\nSecond line.", "Uses a | pipe."])
        self.assertEqual(plan["ac"]["items"][0]["extra"], {"Verification": "U-1"})
        tasks = plan["layers"][0]["tasks"]
        self.assertEqual([t["id"] for t in tasks], ["T1", "T2", "T3"])       # T1 and T3 explicit, the unnumbered one takes T2
        self.assertEqual([t["ac"] for t in tasks], [["AC-1"], ["AC-2"], []])  # AC-9 isn't an AC of this plan: dropped
        self.assertEqual((plan["layers"][0]["roots"], plan["layers"][0]["packs"]), (["."], ["python", "ci-cd"]))
        self.assertEqual([e["path"] for e in plan["files"]["create"]], ["lib/schema.py", "lib/artifacts.py", "scripts/test.sh"])
        self.assertEqual(plan["files"]["create"][0]["note"], "the library")
        self.assertEqual(plan["manual_qa"]["base_url"], "http://localhost:5173")
        self.assertEqual(plan["manual_qa"]["cases"][1]["expected"], "shows")
        text = md.read_text(encoding="utf-8")
        for kept in ("- **Needs:** nothing.", "**Not touched:** `bench/**`", "# Legacy table plan", "Base URL: `http://localhost:5173`"):
            self.assertIn(kept, text)
        self.assertNotIn("- [ ] **T1 Skeleton:**", text)                      # replaced by the fenced list
        again = cli_json(self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write"))
        self.assertEqual((again["adopted"], again["wrote"]), (False, False))

    def test_U_plan_adopt_03_bullet_acs_inline_labels_unnumbered_tasks_and_not_applicable_qa(self) -> None:
        md = self.legacy("legacy-bullets", "bul")
        self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write")
        plan = artifacts.load(md.with_suffix(".json"), "plan")
        self.assertEqual(plan["ac"]["format"], "bullets")
        self.assertEqual([i["text"] for i in plan["ac"]["items"]],
                         ["First thing. Given a bundle, it works.\n- nested detail", "Second thing. It also works."])
        self.assertEqual([(l["layer"], l["roots"], [t["id"] for t in l["tasks"]]) for l in plan["layers"]],
                         [("api", ["."], ["T1", "T2"]), ("ui", ["web", "admin"], ["T3"])])
        self.assertEqual(plan["layers"][0]["tasks"][0]["ac"], ["AC-1"])
        self.assertEqual(plan["files"], {"create": [{"path": "src/new.py", "note": "(new module)"}],
                                          "modify": [{"path": "src/app.py"}, {"path": "src/util.py"}],
                                          "delete": [{"path": "src/gone.py"}]})
        self.assertEqual(plan["manual_qa"], {"applicable": False, "reason": "no UI-observable AC", "cases": []})
        self.assertEqual(plan["workflow"]["type"], "Feature")
        self.run_py(ARTIFACTS_CLI, "check", str(md))
        self.assertIn("Operational checks run elsewhere.", md.read_text(encoding="utf-8"))   # prose kept

    def test_U_plan_adopt_04_crlf_plans_stay_crlf(self) -> None:
        folder = self.tmp / "docs" / "plans"
        folder.mkdir(parents=True)
        md = folder / "crlf.md"
        md.write_bytes(fx("plans/legacy-table.md").replace("\n", "\r\n").encode("utf-8"))
        self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write")
        data = md.read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
        self.run_py(ARTIFACTS_CLI, "check", str(md))
        plan = artifacts.load(md.with_suffix(".json"), "plan")
        self.assertEqual(plan["ac"]["items"][0]["text"], "First criterion.\nSecond line.")

    def test_U_plan_adopt_05_ambiguity_lists_lines_and_writes_nothing(self) -> None:
        md = self.legacy("legacy-ambiguous", "amb")
        before = md.read_bytes()
        failed = self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write", expect=3)
        error = cli_json(failed)["error"]
        self.assertEqual(error["code"], "E_ADOPT_AMBIGUOUS")
        by_line = {e["line"]: e["message"] for e in error["errors"]}
        self.assertIn("**AC-<n>**", by_line["7"])
        self.assertIn("neither `N/A", by_line["11"])
        self.assertTrue(all(e["code"] == "E_ADOPT_AMBIGUOUS" for e in error["errors"]))
        self.assertEqual(md.read_bytes(), before)
        self.assertFalse(md.with_suffix(".json").exists())
        self.assertFalse((self.tmp / ".workflow").exists())
        result = planadopt.adopt_text(before.decode("utf-8"), "amb")
        self.assertEqual((result.text, result.plan), (None, None))

    def test_U_plan_adopt_06_it_is_deterministic_ignores_code_blocks_and_refuses_id_clashes(self) -> None:
        text = fx("plans/legacy-table.md")
        self.assertEqual(planadopt.adopt_text(text, "x").text, planadopt.adopt_text(text, "x").text)
        decoy = text.replace("## 4. Layer tasks", "## 4. Layer tasks\n\n```md\n### Layer: fake (nothing)\n- [ ] **T99 no**\n```")
        self.assertEqual([l["layer"] for l in planadopt.adopt_text(decoy, "x").plan["layers"]], ["lib"])
        clash = text + "\n### Layer: ui (web-frontend)\n\n- **Roots:** `web`\n\n- [ ] **T1 Same id again**\n"
        # the extra layer sits after Manual QA, so it ends up in that section's range; put it before instead
        clash = text.replace("## 6. File changes", "### Layer: ui (web-frontend)\n\n- [ ] **T1 Same id again**\n\n## 6. File changes")
        found = planadopt.adopt_text(clash, "x")
        self.assertIsNone(found.text)
        self.assertIn("task id T1 is used in layers `lib` and `ui`", found.ambiguities[0]["message"])
        empty = text.replace("- [ ] **T1 Skeleton:** `lib/version.py` and stubs (AC-1).\n", "").replace(
            "- [x] **Second thing:** with no id, covers AC-2 and AC-9.\n", "").replace(
            "- [ ] **T3 Third:** has a nested list\n  - `a`: one\n  - `b`: two\n", "")
        self.assertIn("has no checkbox tasks", planadopt.adopt_text(empty, "x").ambiguities[0]["message"])
        # an existing JSON is backed up too, and replaced
        md = self.legacy()
        md.with_suffix(".json").write_text('{"stale": true}', encoding="utf-8")
        self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write")
        saved = list((self.tmp / ".workflow" / "backups").glob("*/docs/plans/old.json"))
        self.assertEqual(saved[0].read_text(encoding="utf-8"), '{"stale": true}')
        self.run_py(ARTIFACTS_CLI, "check", str(md))

    def test_U_plan_adopt_07_a_plan_that_already_has_fences_is_left_alone(self) -> None:
        md = self.put(with_json=False)
        before = md.read_bytes()
        done = cli_json(self.run_py(ARTIFACTS_CLI, "adopt", str(md), "--write"))
        self.assertEqual((done["adopted"], done["wrote"]), (False, False))
        self.assertIn("already has contract fences", done["reason"])
        self.assertEqual(md.read_bytes(), before)
        self.assertFalse((self.tmp / ".workflow").exists())

    def test_U_plan_adopt_08_every_plan_in_this_repository_adopts_cleanly_or_fails_with_a_list(self) -> None:
        plans = sorted((HUB / "docs" / "plans").glob("*.md"))
        self.assertTrue(plans)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in plans}
        clean, listed, fenced = [], [], []
        for path in plans:
            try:
                report = artifacts.adopt_plan(path)
            except ArtifactError as err:
                self.assertEqual(err.code, "E_ADOPT_AMBIGUOUS", path.name)
                self.assertTrue(err.errors, path.name)
                self.assertTrue(all(e["message"] and e["code"] == "E_ADOPT_AMBIGUOUS" for e in err.errors), path.name)
                listed.append(path.name)
                continue
            if not report["adopted"] and "already has contract fences" in (report.get("reason") or ""):
                self.assertTrue(report["dry_run"] and not report["wrote"], path.name)
                fenced.append(path.name)
                continue
            self.assertTrue(report["adopted"] and report["dry_run"] and not report["wrote"], path.name)
            self.assertGreater(report["ac"], 0, path.name)
            self.assertGreater(report["tasks"], 0, path.name)
            clean.append(path.name)
        self.assertEqual(len(clean) + len(listed) + len(fenced), len(plans))
        self.assertGreater(len(clean) + len(fenced), 0)  # legacy adopt and/or already-fenced plans
        print(f"\n  plan adopt sweep: {len(clean)} adopt cleanly, {len(fenced)} already fenced, "
              f"{len(listed)} fail with a list (of {len(plans)} files in docs/plans)", file=sys.stderr)
        for path in plans:                                                   # a dry run never touches the tree
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before[path], path.name)
        self.assertFalse((HUB / "docs" / "plans" / "daedalus-hardening-p1b.json").exists())


class Backups(TempCase):
    def test_U_migrate_backup_01_the_helper_copies_by_relative_path_and_never_overwrites(self) -> None:
        (self.tmp / "docs").mkdir()
        target = self.tmp / "docs" / "a.md"
        target.write_text("v1", encoding="utf-8")
        first = migrate.backup(self.tmp, [target, self.tmp / "missing.md"], stamp="20261201T100000Z")
        target.write_text("v2", encoding="utf-8")
        second = migrate.backup(self.tmp, [target], stamp="20261201T100000Z")
        self.assertEqual(first.name, "20261201T100000Z")
        self.assertEqual(second.name, "20261201T100000Z-2")
        self.assertEqual((first / "docs" / "a.md").read_text(encoding="utf-8"), "v1")
        self.assertEqual((second / "docs" / "a.md").read_text(encoding="utf-8"), "v2")
        self.assertIsNone(migrate.backup(self.tmp, [self.tmp / "nope"]))
        migrate.backup(self.tmp, [target])
        ignore = (self.tmp / ".workflow" / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(ignore.count("backups/"), 1)
        self.assertRegex(migrate.utc_stamp(0), r"^19700101T000000Z$")


# ---------------------------------------------------------------- Chunk 3 (T13, T14): bundles, review and QA records
# These tests build real git repositories and run argus-bundle.sh, so they need `git`, `jq` and a writable temp
# folder (run them outside a read-only sandbox).

BUNDLE = SCRIPTS / "argus-bundle.sh"
os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "T",
                   "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "T",
                   "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                   "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"})


def git(repo: Path, *args: str, check: bool = True, env: Optional[Dict[str, str]] = None) -> str:
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=120,
                          env={**os.environ, **(env or {})})
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout


class GitCase(TempCase):
    """A temporary repository on branch `feature`, one commit ahead of `main`, plus a fake `gh` that always fails
    (so the bundle script never reaches the network)."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "core.autocrlf", "false")
        git(self.repo, "remote", "add", "origin", "https://example.invalid/acme/demo.git")
        self.put("a.txt", "a\n")
        self.put("src/mod.py", "VALUE = 1\n")
        self.put(".gitignore", "*.log\nbuild/\n")
        self.put("docs/plans/demo.md", "plan\n")
        self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.put("src/mod.py", "VALUE = 2\n")
        self.commit("feature work")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (self.bin / "gh").chmod(0o755)

    def put(self, rel: str, text: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def commit(self, message: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD").strip()

    def bundle(self, *args: str, expect: Optional[int] = 0, extra_path: Optional[Path] = None,
               env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        path = os.pathsep.join(str(p) for p in ([extra_path] if extra_path else []) + [self.bin]) + os.pathsep + os.environ["PATH"]
        done = subprocess.run(["bash", str(BUNDLE), "--local", *args], cwd=str(self.repo), capture_output=True, text=True,
                              timeout=120, env={**os.environ, "PATH": path, "TMPDIR": str(self.tmp), **(env or {})})
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr + done.stdout)
        return done

    @staticmethod
    def keys(done: subprocess.CompletedProcess) -> Dict[str, str]:
        found: Dict[str, str] = {}
        for line in done.stdout.splitlines():
            key, _eq, value = line.partition("=")
            if _eq and re.match(r"^[A-Z0-9_]+$", key):
                found[key] = value
        return found

    def fingerprint(self, *args: str) -> Dict[str, Any]:
        return cli_json(self.run_py(ARTIFACTS_CLI, "fingerprint", "--repo", str(self.repo), *args))


class BundleWorktree(GitCase):
    def test_U_bundle_worktree_01_untracked_and_modified_files_are_in_the_diff_with_scope_and_fingerprint(self) -> None:
        self.put("src/mod.py", "VALUE = 3\n")                                           # uncommitted edit
        self.put("src/new_module.py", "NEW = True\n")                                    # untracked, not ignored
        keys = self.keys(self.bundle("--working-tree", "main"))
        self.assertEqual(keys["SCOPE"], "working-tree")
        self.assertEqual(keys["FINGERPRINT"], self.fingerprint()["overall"])
        patch = Path(keys["BUNDLE"], "diff.patch").read_text(encoding="utf-8")
        self.assertIn("+VALUE = 3", patch)
        self.assertIn("+++ b/src/new_module.py", patch)
        self.assertIn("+NEW = True", patch)
        self.assertNotIn("VALUE = 1\n+VALUE = 2", patch)                                 # the committed change is a single diff from the merge base
        files = {f["path"] for f in json.loads(Path(keys["BUNDLE"], "pr.json").read_text(encoding="utf-8"))["files"]}
        self.assertEqual(files, {"src/mod.py", "src/new_module.py"})
        info = json.loads(Path(keys["BUNDLE_JSON"]).read_text(encoding="utf-8"))
        main_sha = git(self.repo, "rev-parse", "main").strip()
        self.assertEqual(info, {
            "repository": "acme/demo", "branch": "feature", "head_sha": git(self.repo, "rev-parse", "HEAD").strip(),
            "base_ref": "main", "base_sha": main_sha, "merge_base": main_sha, "scope": "working-tree",
            "review_id": keys["REVIEW_ID"], "fingerprint": {"overall": keys["FINGERPRINT"], "roots": {".": keys["FINGERPRINT"]}}})
        self.assertIn("+wt-", keys["REVIEW_ID"])
        self.assertRegex(keys["FINGERPRINT"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(keys["SHA"], info["head_sha"])
        self.assertFalse(Path(keys["ROOT"], "worktree.index").exists(), "the temporary index is removed")
        self.bundle_cleanup(keys)

    def test_U_bundle_worktree_02_ignored_and_generated_files_are_not_in_the_diff(self) -> None:
        self.put("debug.log", "noise\n")
        self.put("build/out.bin", "noise\n")
        self.put("docs/reviews/old.md", "an old review\n")
        self.put("docs/qa/old.md", "an old QA report\n")
        self.put(".workflow/runs/r1/state.json", "{}\n")
        self.put("src/real.py", "REAL = 1\n")
        keys = self.keys(self.bundle("--working-tree", "main"))
        patch = Path(keys["BUNDLE"], "diff.patch").read_text(encoding="utf-8")
        for absent in ("debug.log", "build/out.bin", "docs/reviews", "docs/qa", ".workflow/runs"):
            self.assertNotIn(absent, patch, absent)
        self.assertIn("src/real.py", patch)
        self.assertEqual(keys["FINGERPRINT"], self.fingerprint()["overall"])
        clean = self.keys(self.bundle("--working-tree", "main"))                          # same tree, same fingerprint
        self.assertEqual(clean["FINGERPRINT"], keys["FINGERPRINT"])
        self.bundle_cleanup(keys)
        self.bundle_cleanup(clean)

    def test_U_bundle_worktree_03_the_developers_index_is_untouched(self) -> None:
        self.put("src/mod.py", "VALUE = 3\n")
        git(self.repo, "add", "src/mod.py")                                              # staged
        self.put("src/mod.py", "VALUE = 4\n")                                            # and edited again (partially staged)
        self.put("staged_new.py", "S = 1\n")
        git(self.repo, "add", "staged_new.py")
        self.put("untracked.py", "U = 1\n")

        def state() -> Dict[str, Any]:
            return {"cached": git(self.repo, "diff", "--cached"), "unstaged": git(self.repo, "diff"),
                    "status": git(self.repo, "status", "--porcelain=v2"), "refs": git(self.repo, "for-each-ref"),
                    "index": (self.repo / ".git" / "index").read_bytes(),
                    "tree": {p.name: p.read_bytes() for p in self.repo.rglob("*.py")},
                    "head": git(self.repo, "rev-parse", "HEAD")}

        before = state()
        keys = self.keys(self.bundle("--working-tree", "main"))
        self.assertEqual(state(), before)
        self.assertFalse((self.repo / ".git" / "index.lock").exists())
        self.assertIn("+VALUE = 4", Path(keys["BUNDLE"], "diff.patch").read_text(encoding="utf-8"))   # the working tree, not the index
        self.bundle_cleanup(keys)

    def test_U_bundle_worktree_04_a_tree_that_changes_while_bundling_aborts(self) -> None:
        self.put("src/mod.py", "VALUE = 3\n")
        shim = self.tmp / "shim"
        shim.mkdir()
        real = shutil.which("git")
        mutate = self.repo / "src" / "mod.py"
        (shim / "git").write_text(
            "#!/bin/sh\n"
            'if [ "$3" = "diff" ] && [ "$4" = "--cached" ] && [ "$5" != "--numstat" ]; then\n'
            f'  echo "VALUE = 99" > "{mutate}"\n'
            "fi\n"
            f'exec "{real}" "$@"\n', encoding="utf-8")
        (shim / "git").chmod(0o755)
        done = self.bundle("--working-tree", "main", expect=None, extra_path=shim)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("tree changed while bundling", done.stderr)
        self.assertNotIn("FINGERPRINT=", done.stdout)
        self.assertEqual(mutate.read_text(encoding="utf-8"), "VALUE = 99\n")
        steady = self.bundle("--working-tree", "main")                                    # no mutation: it works
        self.assertIn("FINGERPRINT=", steady.stdout)

    def test_U_bundle_worktree_05_head_mode_keeps_0_4_0_behavior_and_warns_on_a_dirty_tree(self) -> None:
        clean = self.keys(self.bundle("main"))
        self.assertNotIn("WARNING", self.bundle("main").stdout)
        self.assertEqual(clean["SCOPE"], "head")
        self.assertEqual(clean["FINGERPRINT"], self.fingerprint("--rev", "HEAD")["overall"])
        self.assertEqual(clean["FINGERPRINT"], self.fingerprint()["overall"])             # clean checkout: both modes agree
        for key in ("ROOT", "BUNDLE", "CHECKOUT", "COMPARE", "RIGHT_LINES", "REPO", "N", "SHA", "SHA7", "REVIEW_ID",
                    "TICKET_KEYS", "FILES_CHANGED", "DIFF_LINES"):
            self.assertIn(key, clean, key)
        self.assertEqual(clean["REVIEW_ID"], f"acme/demo@feature:{clean['SHA']}")          # no working-tree suffix
        self.assertEqual(clean["FILES_CHANGED"], "1")
        self.put("src/mod.py", "VALUE = 3\n")
        self.put("loose.py", "L = 1\n")
        dirty_run = self.bundle("main")
        dirty = self.keys(dirty_run)
        self.assertIn("WARNING=uncommitted changes are not reviewed (HEAD only)", dirty_run.stdout)
        self.assertEqual(dirty["SCOPE"], "head")
        self.assertEqual(dirty["FINGERPRINT"], clean["FINGERPRINT"], "head mode fingerprints HEAD, not the dirty tree")
        self.assertNotEqual(dirty["FINGERPRINT"], self.fingerprint()["overall"])
        patch = Path(dirty["BUNDLE"], "diff.patch").read_text(encoding="utf-8")
        self.assertNotIn("loose.py", patch)
        self.assertNotIn("VALUE = 3", patch)
        info = json.loads(Path(dirty["BUNDLE_JSON"]).read_text(encoding="utf-8"))
        self.assertEqual((info["scope"], info["fingerprint"]["overall"]), ("head", dirty["FINGERPRINT"]))
        done = self.bundle("--working-tree", "--bogus", expect=1)
        self.assertIn("unknown option", done.stderr)
        for keys in (clean, dirty):
            self.bundle_cleanup(keys)

    def test_U_bundle_worktree_06_the_assembled_review_validates_and_its_digests_come_from_the_bundle(self) -> None:
        self.put("src/new_module.py", "NEW = True\n")
        keys = self.keys(self.bundle("--working-tree", "main"))
        findings = {"schema": "daedalus.review-findings/1", "stacks": ["python"], "findings": [
            {"id": "abc1234-1", "severity": "important", "category": "correctness", "title": "A consequence"},
            {"id": "abc1234-2", "severity": "consider", "category": "pattern_fit", "title": "Another"}]}
        findings_file = self.write_json("findings.json", findings)
        body = (self.repo / "docs" / "reviews" / "demo.md")
        body.parent.mkdir(parents=True)
        text = ReviewCheck.BODY + "\n[findings.json](demo.json)\n"
        body.write_bytes(text.encode("utf-8"))
        done = cli_json(self.run_py(ARTIFACTS_CLI, "review-assemble", "--bundle", keys["BUNDLE"], "--findings", str(findings_file),
                                    "--body", str(body), "--repo", str(self.repo), cwd=self.repo))
        target = body.with_suffix(".json")
        self.assertEqual(done["json"], str(target))
        record = artifacts.load(target, "review")                                         # validates against the schema
        self.assertEqual((record["scope"], record["repo"], record["branch"], record["head_sha"]),
                         ("working-tree", "acme/demo", "feature", keys["SHA"]))
        self.assertEqual(record["source_fingerprint"], {"overall": keys["FINGERPRINT"], "roots": {".": keys["FINGERPRINT"]}})
        self.assertEqual(record["body_sha256"], artifacts.digest_bytes(text.encode("utf-8")))
        self.assertEqual(record["body_path"], "docs/reviews/demo.md")
        self.assertEqual(record["claim"], findings)
        self.assertEqual(record["review_id"], keys["REVIEW_ID"])
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(target), cwd=self.repo))["findings"], 2)
        self.assertEqual(record["source_fingerprint"]["overall"], self.fingerprint()["overall"],
                         "the review's fingerprint is the one `artifacts.py fingerprint` reports for that tree")
        # a digest the model puts in the findings can't reach the record: the schema has no place for one
        sneaky = self.write_json("sneaky.json", dict(findings, source_fingerprint={"overall": SHA}))
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "review-assemble", "--bundle", keys["BUNDLE"], "--findings", str(sneaky),
                                      "--body", str(body), "--out", str(self.tmp / "out.json"), expect=3, cwd=self.repo))["error"]
        self.assertEqual(failed["code"], "E_ROLE_OUTPUT_INVALID")
        self.assertFalse((self.tmp / "out.json").exists())
        # a body that disagrees with the claim: nothing is written
        edited = self.write_json("edited.json", dict(findings, findings=findings["findings"][:1]))
        failed = cli_json(self.run_py(ARTIFACTS_CLI, "review-assemble", "--bundle", keys["BUNDLE"], "--findings", str(edited),
                                      "--body", str(body), "--out", str(self.tmp / "out2.json"), expect=3, cwd=self.repo))["error"]
        self.assertEqual(failed["code"], "E_REVIEW_DISAGREES")
        self.assertFalse((self.tmp / "out2.json").exists())
        body.write_bytes((text + "late edit\n").encode("utf-8"))                          # edited after assembly
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(target), expect=3, cwd=self.repo))["error"]["code"],
                         "E_REPORT_EDITED")
        self.run_py(ARTIFACTS_CLI, "review-assemble", "--bundle", str(self.tmp / "nope"), "--findings", str(findings_file),
                    "--body", str(body), expect=4, cwd=self.repo)
        broken = self.tmp / "broken"
        broken.mkdir()
        (broken / "bundle.json").write_text(json.dumps({"scope": "elsewhere"}), encoding="utf-8")
        refused = cli_json(self.run_py(ARTIFACTS_CLI, "review-assemble", "--bundle", str(broken), "--findings", str(findings_file),
                                       "--body", str(body), expect=4, cwd=self.repo))["error"]
        self.assertEqual(refused["code"], "E_BUNDLE")
        self.bundle_cleanup(keys)

    def bundle_cleanup(self, keys: Dict[str, str]) -> None:
        subprocess.run(["bash", str(BUNDLE), "--cleanup", keys["ROOT"]], capture_output=True, text=True, timeout=60)


class QaAssemble(GitCase):
    CASES = {"schema": "daedalus.qa-cases/1", "cases": [
        {"ac": "demo:AC-1", "case": "opens", "route": "/x", "steps": ["Open /x"], "verdict": "PASS",
         "expected": "it opens", "actual": "it opened", "evidence": ["run-1/AC-1.png"]},
        {"ac": "demo:AC-2", "case": "saves", "route": "/x", "verdict": "PASS", "expected": "saved", "actual": "saved",
         "evidence": ["run-1/AC-2.png"]}]}

    def cases(self, *verdicts: str, name: str = "cases.json") -> Path:
        cases = [dict(self.CASES["cases"][i % 2], ac=f"demo:AC-{i + 1}", verdict=v) for i, v in enumerate(verdicts)]
        return self.write_json(name, {"schema": "daedalus.qa-cases/1", "cases": cases})

    def assemble(self, cases: Path, *extra: str, expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        return self.run_py(ARTIFACTS_CLI, "qa-assemble", "--cases", str(cases), "--slug", "demo", "--repo", str(self.repo),
                           "--ts", "2026-12-01T10:05:09Z", *extra, expect=expect, cwd=self.repo)

    def test_U_artifacts_qa_01_the_verdict_is_computed_not_copied(self) -> None:
        for verdicts, expected in ((("PASS", "PASS"), "PASS"), (("PASS", "BLOCKED"), "BLOCKED"), (("BLOCKED", "FAIL", "PASS"), "FAIL"),
                                   (("FAIL",), "FAIL"), (("BLOCKED",), "BLOCKED")):
            with self.subTest(verdicts):
                shutil.rmtree(str(self.repo / "docs" / "qa"), ignore_errors=True)
                done = cli_json(self.assemble(self.cases(*verdicts)))
                self.assertEqual(done["verdict"], expected)
                self.assertEqual(json.loads(Path(done["json"]).read_text(encoding="utf-8"))["verdict"], expected)
                self.assertIn(f"- **Verdict:** {expected}", Path(done["md"]).read_text(encoding="utf-8"))
        self.assertEqual([artifacts.qa_verdict(c) for c in ([], [{"verdict": "PASS"}])], ["PASS", "PASS"])
        smuggled = self.write_json("smuggled.json", dict(self.CASES, verdict="PASS", cases=[dict(self.CASES["cases"][0], verdict="FAIL")]))
        failed = cli_json(self.assemble(smuggled, expect=3))["error"]                      # a verdict can't be passed in
        self.assertEqual(failed["code"], "E_ROLE_OUTPUT_INVALID")
        reply_file = self.tmp / "reply.txt"                                                # a whole reply with a fenced block works
        reply_file.write_text("Done testing.\n\n```json\n" + json.dumps(self.CASES) + "\n```\n", encoding="utf-8")
        shutil.rmtree(str(self.repo / "docs" / "qa"), ignore_errors=True)
        self.assertEqual(cli_json(self.assemble(reply_file))["verdict"], "PASS")

    def test_U_artifacts_qa_02_facts_are_collected_and_the_report_checks(self) -> None:
        plan = self.put("docs/plans/demo.md", (FIX / "plans" / "fenced-table.md").read_text(encoding="utf-8"))
        shutil.copy(str(FIX / "plans" / "fenced-table.md"), str(plan))
        self.commit("add a fenced plan")
        done = cli_json(self.assemble(self.cases("PASS", "FAIL"), "--base-url-kind", "mockup", "--auth-mode", "attended",
                                      "--design-reference", "docs/plans/mockups/demo.html", "--plan", str(plan)))
        record = artifacts.load(done["json"], "qa")
        head = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual((record["slug"], record["run"], record["commit"], record["dirty"], record["ts"]),
                         ("demo", 1, head, False, "2026-12-01T10:05:09Z"))
        self.assertEqual((record["base_url_kind"], record["auth_mode"], record["design_reference"]),
                         ("mockup", "attended", "docs/plans/mockups/demo.html"))
        self.assertEqual(record["source_fingerprint"]["overall"], self.fingerprint()["overall"])   # QA files are excluded, so it still matches
        self.assertEqual(record["plan_ref"]["path"], "docs/plans/demo.md")
        self.assertEqual(record["plan_ref"]["plan_digest"], artifacts.load_plan(plan)[1])
        self.assertEqual(Path(done["json"]).name, "demo-qa-1.json")
        self.assertTrue(cli_json(self.run_py(ARTIFACTS_CLI, "check", done["md"], cwd=self.repo))["ok"])
        self.assertTrue(cli_json(self.run_py(ARTIFACTS_CLI, "check", done["json"], cwd=self.repo))["ok"])
        second = cli_json(self.assemble(self.cases("PASS", "PASS")))                       # the next run number; the tree is still clean
        self.assertEqual((second["run"], second["dirty"]), (2, False))
        self.put("src/mod.py", "VALUE = 5\n")                                              # a dirty tree
        third = cli_json(self.assemble(self.cases("PASS", "PASS")))
        self.assertEqual((third["run"], third["dirty"], third["commit"]), (3, True, head))
        self.assertNotEqual(third["source_fingerprint"]["overall"], record["source_fingerprint"]["overall"])
        explicit = cli_json(self.assemble(self.cases("PASS"), "--run", "7"))
        self.assertEqual(Path(explicit["json"]).name, "demo-qa-7.json")
        clash = cli_json(self.assemble(self.cases("PASS"), "--run", "7", expect=3))["error"]    # never overwrites a run
        self.assertEqual(clash["code"], "E_QA_EXISTS")
        md = Path(done["md"])
        md.write_text(md.read_text(encoding="utf-8").replace("| FAIL |", "| PASS |"), encoding="utf-8")
        self.assertEqual(cli_json(self.run_py(ARTIFACTS_CLI, "check", str(md), expect=3, cwd=self.repo))["error"]["code"], "E_REPORT_EDITED")

    def test_U_artifacts_qa_03_the_report_keeps_the_template_layout(self) -> None:
        cases = self.write_json("cases.json", {"schema": "daedalus.qa-cases/1", "cases": [
            dict(self.CASES["cases"][0], verdict="BLOCKED", actual="no app was running")],
            "blocked": [{"case": "demo:AC-1", "blocker": "app not running", "user_action": "start it"}],
            "mockup_comparison": [{"element": "Save button (AC-2)", "mockup": "blue", "actual": "n/a", "result": "not compared"}],
            "observations": ["the tab title is wrong"]})
        done = cli_json(self.assemble(cases, "--base-url-kind", "mockup"))
        text = Path(done["md"]).read_text(encoding="utf-8")
        for heading in ("# Manual QA: demo — run 1", "## Results", "## Cases", "### demo:AC-1 — opens", "## Mockup comparison",
                        "## Blocked", "## Observations (not graded)"):
            self.assertIn(heading, text)
        for label in ("- **Plan:**", "- **Date (UTC):** 2026-12-01 10:05", "- **Commit:**", "- **Base URL / API:** mockup",
                      "- **Auth:** mode none", "- **Design reference:** none", "- **Verdict:** BLOCKED", "- **Route:** /x",
                      "- **Expected (from AC):**", "- **Actual:** no app was running", "- **Console / network:** none"):
            self.assertIn(label, text)
        self.assertIn("| AC | Case | Verdict | Evidence | Note |", text)
        self.assertEqual(done["verdict"], "BLOCKED")

    def test_U_artifacts_qa_04_bad_input_is_refused_and_nothing_is_written(self) -> None:
        empty = self.write_json("empty.json", {"schema": "daedalus.qa-cases/1", "cases": []})
        self.assertEqual(cli_json(self.assemble(empty, expect=4))["error"]["code"], "E_QA_INPUT")
        bare = self.write_json("bare.json", {"schema": "daedalus.qa-cases/1", "cases": [dict(self.CASES["cases"][0], ac="AC-1")]})
        self.assertEqual(cli_json(self.assemble(bare, expect=3))["error"]["code"], "E_ROLE_OUTPUT_INVALID")
        slug = self.run_py(ARTIFACTS_CLI, "qa-assemble", "--cases", str(self.cases("PASS")), "--slug", "Bad Slug", "--repo",
                           str(self.repo), expect=4, cwd=self.repo)
        self.assertEqual(cli_json(slug)["error"]["code"], "E_QA_INPUT")
        outside = self.tmp / "not-a-repo"
        outside.mkdir()
        nogit = self.run_py(ARTIFACTS_CLI, "qa-assemble", "--cases", str(self.cases("PASS")), "--slug", "demo", "--repo",
                            str(outside), expect=4, cwd=outside)
        self.assertEqual(cli_json(nogit)["error"]["code"], "E_QA_INPUT")
        self.run_py(ARTIFACTS_CLI, "qa-assemble", "--cases", str(self.cases("PASS")), "--slug", "demo", "--auth-mode", "root", expect=2, cwd=self.repo)
        self.assertFalse((self.repo / "docs" / "qa").exists())
        self.assertFalse((outside / "docs").exists())
        git(self.repo, "checkout", "-q", "--orphan", "fresh")                              # no commit yet: commit "none", dirty
        git(self.repo, "rm", "-rf", "-q", "--cached", ".")
        orphan = cli_json(self.assemble(self.cases("PASS")))
        self.assertEqual((orphan["commit"], orphan["dirty"]), ("none", True))


class BuildQaScripts(GitCase):
    """AC-7 / PF-6: the QA plugin's own copy of artifacts.py, scripts/lib/ and the schemas runs `qa-assemble`."""

    BUILD_ROOT: Optional[Path] = None
    CASES = QaAssemble.CASES
    cases = QaAssemble.cases

    @classmethod
    def setUpClass(cls) -> None:
        cls.BUILD_ROOT = Path(tempfile.mkdtemp(prefix="build-", dir=ROOT))
        out = cls.BUILD_ROOT / "out"
        done = subprocess.run(["bash", str(HUB / "scripts" / "build-plugin.sh"), "--out", str(out)], capture_output=True,
                              text=True, timeout=300)
        if done.returncode != 0:
            raise AssertionError(done.stderr + done.stdout)

    def fresh_build(self) -> Path:
        copy = self.tmp / "built"
        shutil.copytree(str(self.BUILD_ROOT / "out"), str(copy))
        return copy

    def assemble_with(self, script: Path, out_dir: Path, expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        return self.run_py(script, "qa-assemble", "--cases", str(self.cases("PASS", "BLOCKED")), "--slug", "demo", "--repo",
                           str(self.repo), "--out-dir", str(out_dir), "--ts", "2026-12-01T10:05:09Z", "--base-url-kind", "mockup",
                           expect=expect, cwd=self.repo)

    def test_U_build_qa_scripts_02_the_built_qa_plugin_runs_qa_assemble_and_matches_the_main_plugin(self) -> None:
        built = self.fresh_build()
        qa_scripts, main_scripts = built / "plugins" / "daedalus-qa" / "scripts", built / "plugins" / "daedalus" / "scripts"
        self.assertTrue((qa_scripts / "artifacts.py").is_file() and (qa_scripts / "lib" / "artifacts.py").is_file())
        schema_files = sorted(p.name for p in (qa_scripts / "schemas").glob("*.schema.json"))
        self.assertEqual(schema_files, sorted(p.name for p in SCHEMAS.glob("*.schema.json")))      # every schema, no SKILL.md
        self.assertFalse((built / "plugins" / "daedalus-qa" / "skills" / "workflow-artifacts").exists())
        qa_done = cli_json(self.assemble_with(qa_scripts / "artifacts.py", self.tmp / "qa-out"))
        main_done = cli_json(self.assemble_with(main_scripts / "artifacts.py", self.tmp / "main-out"))
        self.assertEqual(qa_done["verdict"], "BLOCKED")
        qa_record, main_record = (json.loads(Path(d["json"]).read_text(encoding="utf-8")) for d in (qa_done, main_done))
        self.assertEqual(qa_record, main_record)
        self.assertEqual(artifacts.digest(qa_record), artifacts.digest(main_record))
        self.assertEqual(Path(qa_done["md"]).read_text(encoding="utf-8"), Path(main_done["md"]).read_text(encoding="utf-8"))
        self.assertTrue(cli_json(self.run_py(qa_scripts / "artifacts.py", "check", qa_done["md"], cwd=self.repo))["ok"])
        self.assertEqual(qa_record["source_fingerprint"]["overall"], self.fingerprint()["overall"])

    def test_U_build_qa_scripts_02_a_build_without_the_schema_copy_fails_with_E_SCHEMA_DIR_MISSING(self) -> None:
        built = self.fresh_build()
        qa_scripts = built / "plugins" / "daedalus-qa" / "scripts"
        shutil.rmtree(str(qa_scripts / "schemas"))
        failed = self.assemble_with(qa_scripts / "artifacts.py", self.tmp / "qa-out", expect=None)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(cli_json(failed)["error"]["code"], "E_SCHEMA_DIR_MISSING")
        self.assertFalse((self.tmp / "qa-out").exists())

    def test_U_build_qa_scripts_03_check_mode_flags_a_missing_schema_copy_and_a_version_mismatch(self) -> None:
        script = (HUB / "scripts" / "build-plugin.sh").read_text(encoding="utf-8")
        self.assertIn('QA_SCHEMA_DEST = "scripts/schemas"', script)
        self.assertIn('"artifacts.py"', script)
        version = (SCRIPTS / "lib" / "version.py").read_text(encoding="utf-8")
        match = re.search(r'^VERSION = "([^"]+)"', script, re.M)
        self.assertIsNotNone(match)
        self.assertIn(f'DAEDALUS_VERSION = "{match.group(1)}"', version)                  # the check passes on the hub itself
        copy = self.tmp / "hub"                                                         # a hub copy whose version.py disagrees
        (copy / "scripts").mkdir(parents=True)
        (copy / ".claude" / "scripts" / "lib").mkdir(parents=True)
        shutil.copy(str(HUB / "scripts" / "build-plugin.sh"), str(copy / "scripts" / "build-plugin.sh"))
        (copy / ".claude" / "scripts" / "lib" / "version.py").write_text(version.replace(match.group(1), "9.9.9"), encoding="utf-8")
        git(copy, "init", "-q")
        done = subprocess.run(["bash", str(copy / "scripts" / "build-plugin.sh"), "--check"], capture_output=True, text=True,
                              timeout=60, cwd=str(copy))
        self.assertEqual(done.returncode, 1, done.stderr + done.stdout)
        self.assertIn("version mismatch", done.stdout)
        self.assertIn("9.9.9", done.stdout)


if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv[1:] else 1
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=verbosity, exit=False).result
    finally:
        shutil.rmtree(str(ROOT), ignore_errors=True)
    sys.exit(0 if result.wasSuccessful() else 1)
PY
