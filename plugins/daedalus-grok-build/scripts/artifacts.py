#!/usr/bin/env python3
"""Daedalus artifact tool: schemas, canonical digests, reports, plan fences, evidence and migrations.

Usage:
  artifacts.py validate <file.json> [--kind KIND]   check an artifact against its schema (N and N-1 accepted)
  artifacts.py digest <file.json>                   print the canonical digest (sha256:<hex>)
  artifacts.py render <json> [--out MD | --stdout]   Markdown report (handoff, test-report, qa) with the digest markers
  artifacts.py check <report.md | review.json | plan.md> [--json PATH]
                                                    E_REPORT_STALE / E_REPORT_EDITED, review body agreement, or plan
                                                    fences against the plan JSON (0 ok, 3 diverged, 4 invalid, 5 legacy)
  artifacts.py sync <plan.md> --from md|json [--repo DIR]   resolve a plan/JSON divergence (backs up what it replaces)
  artifacts.py adopt <plan.md> [--write] [--repo DIR]       fence a 0.4.0 plan (dry run unless --write)
  artifacts.py extract --kind KIND [--context FILE]  validate the last json block of a role reply on stdin (exit 3 on errors)
  artifacts.py fingerprint [--repo DIR] [--root R]... [--rev REV] [--exclude GLOB]... [--entries]
                                                    source fingerprint of the working tree (or REV): overall and per-root
  artifacts.py migrate <file> [--dry-run] [--repo DIR]      move a file from N-1 to N with a backup (refuses newer/older)
  artifacts.py review-assemble --bundle DIR --findings FILE --body MD [--out JSON] [--plan PLAN.md] [--repo DIR]
                                                    write the review JSON (daedalus.review/1) from the bundle's facts
  artifacts.py qa-assemble --cases FILE --slug SLUG [--run N] [--plan PLAN.md] [--base-url-kind K] [--auth-mode M]
                           [--design-reference REF] [--repo DIR] [--out-dir DIR] [--ts ISO] [--root R]...
                                                    write docs/qa/<slug>-qa-N.{json,md}; the verdict is computed

Exit codes: 0 ok, 2 usage, 3 rejected (validation, divergence, stale or edited report), 4 invalid or unreadable input,
5 legacy input (a plan with no fences); 1 for a command that isn't implemented. Errors print `error: CODE: message` and `fix: ...` on stderr and
`{"error": {code, message, fix}}` on stdout. Run it as `python3 -I artifacts.py ...`: only this file's own real
folder is put on sys.path, never the current folder.

Python 3.8+, standard library only.
"""
from __future__ import annotations

import os
import sys

if sys.version_info < (3, 8):
    sys.exit("artifacts.py needs Python 3.8 or newer")

_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, _HERE)

import argparse  # noqa: E402
import json  # noqa: E402
from typing import Any, Callable, Dict, List, Optional  # noqa: E402

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REJECTED, EXIT_INVALID, EXIT_LEGACY = 0, 1, 2, 3, 4, 5

QA_BASE_URL_KINDS = ("local", "mockup", "staging", "other", "none")
QA_AUTH_MODES = ("attended", "unattended", "none")


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # argparse calls this for every usage problem
        raise _UsageError(f"{self.prog}: {message}")


def _report(code: str, message: str, fix: str, extra: Optional[Dict[str, Any]] = None) -> None:
    error: Dict[str, Any] = {"code": code, "message": message, "fix": fix}
    error.update(extra or {})
    print(f"error: {code}: {message}\nfix: {fix}", file=sys.stderr)
    print(json.dumps({"error": error}, ensure_ascii=False))


def _build() -> argparse.ArgumentParser:
    parser = _Parser(prog="artifacts.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    validate = sub.add_parser("validate", help="validate an artifact file")
    validate.add_argument("file")
    validate.add_argument("--kind", default=None)
    digest = sub.add_parser("digest", help="print the canonical digest of a JSON file")
    digest.add_argument("file")
    render = sub.add_parser("render", help="render a handoff, test report or QA record to Markdown")
    render.add_argument("file")
    render.add_argument("--out", default=None, help="where to write the Markdown (default: next to the JSON, .md)")
    render.add_argument("--stdout", action="store_true", help="print the Markdown instead of writing it")
    check = sub.add_parser("check", help="check a report, a review record or a plan")
    check.add_argument("path")
    check.add_argument("--json", default=None, help="the JSON a report was rendered from (default: same name, .json)")
    sync = sub.add_parser("sync", help="resolve a plan/JSON divergence")
    sync.add_argument("plan")
    sync.add_argument("--from", dest="source", choices=("md", "json"), required=True)
    sync.add_argument("--repo", default=None, help="repository root for the backup (default: found from the plan)")
    adopt = sub.add_parser("adopt", help="adopt a 0.4.0 plan (dry run unless --write)")
    adopt.add_argument("plan")
    adopt.add_argument("--write", action="store_true")
    adopt.add_argument("--repo", default=None)
    extract = sub.add_parser("extract", help="validate the last json block of a role reply read from stdin")
    extract.add_argument("--kind", required=True)
    extract.add_argument("--context", default=None,
                         help="JSON file with runnable / untrusted / ac lists for a test-report")
    fp = sub.add_parser("fingerprint", help="source fingerprint of the working tree or a revision")
    fp.add_argument("--repo", default=".")
    fp.add_argument("--root", action="append", default=None,
                    help="a root to digest on its own (repeatable; default: the profile's roots, else .)")
    fp.add_argument("--rev", default=None, help="fingerprint this revision's tree instead of the working tree")
    fp.add_argument("--exclude", action="append", default=[], help="extra glob to exclude (repeatable)")
    fp.add_argument("--entries", action="store_true", help="also print every (mode, blob, path) entry")
    migrate = sub.add_parser("migrate", help="move an artifact from N-1 to N, with a backup")
    migrate.add_argument("path")
    migrate.add_argument("--dry-run", action="store_true")
    migrate.add_argument("--repo", default=None, help="folder that holds .workflow/backups/ (default: the file's repository)")
    review = sub.add_parser("review-assemble", help="write the review JSON from a bundle, findings and body")
    review.add_argument("--bundle", required=True)
    review.add_argument("--findings", required=True)
    review.add_argument("--body", required=True)
    review.add_argument("--out", default=None, help="default: the body's path with .json")
    review.add_argument("--plan", default=None)
    review.add_argument("--repo", default=None)
    qa = sub.add_parser("qa-assemble", help="write docs/qa/<slug>-qa-N.json and its report")
    qa.add_argument("--cases", required=True)
    qa.add_argument("--slug", required=True)
    qa.add_argument("--run", type=int, default=None)
    qa.add_argument("--plan", default=None)
    qa.add_argument("--base-url-kind", choices=QA_BASE_URL_KINDS, default="none")
    qa.add_argument("--auth-mode", choices=QA_AUTH_MODES, default="none")
    qa.add_argument("--design-reference", default=None)
    qa.add_argument("--repo", default=None)
    qa.add_argument("--out-dir", default=None)
    qa.add_argument("--ts", default=None, help="UTC time, YYYY-MM-DDTHH:MM:SSZ (default: now)")
    qa.add_argument("--root", action="append", default=None)
    return parser


def _cmd_validate(args: argparse.Namespace) -> int:
    from lib import artifacts

    doc = artifacts.load(args.file, args.kind)
    kind, major = artifacts.parse_schema_id(doc["schema"])
    print(json.dumps({"ok": True, "kind": kind, "major": major, "digest": artifacts.digest(doc)}))
    return EXIT_OK


def _cmd_digest(args: argparse.Namespace) -> int:
    from lib import artifacts

    try:
        with open(args.file, encoding="utf-8") as handle:
            doc = json.load(handle)
        print(artifacts.digest(doc))
    except (OSError, ValueError) as err:
        raise artifacts.ArtifactError(artifacts.E_ARTIFACT_READ, f"cannot digest {args.file}: {err}",
                                      "pass a readable JSON file without NaN or infinity") from err
    return EXIT_OK


def _cmd_render(args: argparse.Namespace) -> int:
    from pathlib import Path

    from lib import artifacts

    text = artifacts.render(artifacts.load(args.file))
    if args.stdout:
        sys.stdout.write(text)
        return EXIT_OK
    target = Path(args.out) if args.out else Path(args.file).with_suffix(".md")
    artifacts._atomic_write(target, text)
    print(json.dumps({"ok": True, "md": str(target), "digest": text.split("sha256=", 1)[1].split(" ", 1)[0]}))
    return EXIT_OK


def _cmd_check(args: argparse.Namespace) -> int:
    from lib import artifacts

    print(json.dumps(artifacts.check_path(args.path, args.json), ensure_ascii=False))
    return EXIT_OK


def _cmd_sync(args: argparse.Namespace) -> int:
    from lib import artifacts

    print(json.dumps(artifacts.sync_plan(args.plan, args.source, args.repo), ensure_ascii=False))
    return EXIT_OK


def _cmd_adopt(args: argparse.Namespace) -> int:
    from lib import artifacts

    print(json.dumps(artifacts.adopt_plan(args.plan, args.write, args.repo), ensure_ascii=False))
    return EXIT_OK


def _cmd_extract(args: argparse.Namespace) -> int:
    from lib import artifacts

    context = None
    if args.context:
        try:
            with open(args.context, encoding="utf-8") as handle:
                context = json.load(handle)
        except (OSError, ValueError) as err:
            raise artifacts.ArtifactError(artifacts.E_ARTIFACT_READ, f"cannot read the context file {args.context}: {err}",
                                          "pass a JSON file like {\"runnable\": [\"<root>:<name>\"], \"untrusted\": []}") from err
        if not isinstance(context, dict):
            raise artifacts.ArtifactError(artifacts.E_ARTIFACT_READ, f"{args.context} isn't a JSON object",
                                          "pass a JSON object with runnable / untrusted / ac lists")
    text = sys.stdin.read()
    print(json.dumps(artifacts.extract(text, args.kind, context), ensure_ascii=False))
    return EXIT_OK


def _profile_roots(repo: str) -> Optional[List[str]]:
    """The root paths of `<repo>/.workflow/profile.json`, when it exists and lists any (else None)."""
    from pathlib import Path

    try:
        with open(str(Path(repo) / ".workflow" / "profile.json"), encoding="utf-8") as handle:
            roots = [r["path"] for r in json.load(handle)["roots"] if isinstance(r.get("path"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return roots or None


def _cmd_fingerprint(args: argparse.Namespace) -> int:
    from lib import fingerprint, gitutil

    try:
        top = gitutil.toplevel(args.repo)
    except gitutil.GitError as err:
        raise fingerprint.FingerprintError(fingerprint.E_FP_GIT, f"{args.repo} isn't inside a git repository: {err.message}",
                                           "run it inside a git repository, or pass --repo") from err
    roots = args.root or _profile_roots(str(top)) or ["."]
    result = fingerprint.source(top, roots, rev=args.rev, extra_exclusions=args.exclude)
    out: Dict[str, Any] = {"overall": result.overall, "roots": result.roots, "files": len(result.entries),
                           "scope": "rev" if args.rev else "working-tree"}
    if args.rev:
        out["rev"] = args.rev
    if args.entries:
        out["entries"] = [list(entry) for entry in result.entries]
    print(json.dumps(out, ensure_ascii=False))
    return EXIT_OK


def _cmd_migrate(args: argparse.Namespace) -> int:
    from lib import migrate

    print(json.dumps(migrate.migrate_in(args.path, args.repo, args.dry_run), ensure_ascii=False))
    return EXIT_OK


def _cmd_review_assemble(args: argparse.Namespace) -> int:
    from lib import artifacts

    print(json.dumps(artifacts.review_assemble(args.bundle, args.findings, args.body, args.out, args.repo, args.plan),
                     ensure_ascii=False))
    return EXIT_OK


def _cmd_qa_assemble(args: argparse.Namespace) -> int:
    from lib import artifacts

    roots = args.root or _profile_roots(args.repo or ".") or None
    print(json.dumps(artifacts.qa_assemble(args.cases, args.slug, args.repo, args.run, args.plan, args.base_url_kind,
                                           args.auth_mode, args.design_reference, args.out_dir, args.ts, roots),
                     ensure_ascii=False))
    return EXIT_OK


HANDLERS: Dict[str, Callable[[argparse.Namespace], int]] = {
    "validate": _cmd_validate, "digest": _cmd_digest, "render": _cmd_render, "check": _cmd_check, "sync": _cmd_sync,
    "adopt": _cmd_adopt, "extract": _cmd_extract, "fingerprint": _cmd_fingerprint, "migrate": _cmd_migrate,
    "review-assemble": _cmd_review_assemble, "qa-assemble": _cmd_qa_assemble,
}


def _exit_for(code: str) -> int:
    from lib import artifacts

    if code == artifacts.E_PLAN_LEGACY:
        return EXIT_LEGACY
    if code in (artifacts.E_ARTIFACT_READ, artifacts.E_PLAN_INVALID, artifacts.E_REPORT_MARKERS,
                artifacts.E_ARTIFACT_WRITE, artifacts.E_BUNDLE, artifacts.E_QA_INPUT, "E_FP_GIT", "E_FP_REV",
                "E_MIGRATE_FORMAT"):
        return EXIT_INVALID
    return EXIT_REJECTED


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from lib import artifacts

    try:
        parser = _build()
        args = parser.parse_args(argv)
        if not args.command:
            _report("E_USAGE", "missing a command", "run `artifacts.py --help`")
            return EXIT_USAGE
        handler = HANDLERS.get(args.command)
        if handler is None:
            _report("E_NOT_IMPLEMENTED", f"`{args.command}` isn't implemented",
                    "use the commands listed in `artifacts.py --help`")
            return EXIT_FAILED
        return handler(args)
    except _UsageError as err:
        _report("E_USAGE", str(err), "run `artifacts.py <command> --help`")
        return EXIT_USAGE
    except artifacts.ArtifactError as err:
        _report(err.code, err.message, err.fix, {"errors": err.errors} if err.errors else None)
        return _exit_for(err.code)
    except OSError as err:
        _report("E_IO", f"{err.strerror or err}" + (f": {err.filename}" if err.filename else ""),
                "check the path and the folder's permissions")
        return EXIT_INVALID
    except NotImplementedError as err:
        _report("E_NOT_IMPLEMENTED", str(err), "use the commands listed in `artifacts.py --help`")
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
