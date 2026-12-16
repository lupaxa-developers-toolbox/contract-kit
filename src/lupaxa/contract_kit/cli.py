"""Command-line discovery, inspection, analysis, and reporting.

Exit codes: 0 success, 2 usage, 3 validation, 4 analysis, 5 execution,
6 file, 7 coverage threshold, 8 compatibility policy, 9 unsupported.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from lupaxa.contract_kit.config import set_config_path
from lupaxa.contract_kit.discover import runtime_discover, scan_path, scan_source
from lupaxa.contract_kit.reports import (
    analyse_declarations,
    build_manifest,
    compare_manifests,
    coverage_report,
    dump_manifest,
    load_manifest,
    merge_reports,
    render_coverage,
    render_documentation,
    statistics_report,
    write_coverage_csv,
)
from lupaxa.contract_kit.version import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the contractkit command and return a documented exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if getattr(args, "config", None):
        set_config_path(args.config)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 6
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 3
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 6


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contractkit")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--colour", "--color", default="auto", choices=["auto", "always", "never"])
    parser.add_argument("--format", default="text", choices=["text", "json", "markdown", "html", "rst", "csv"])
    parser.add_argument("--output")
    parser.add_argument("--config")
    parser.add_argument("--filter", default="", help="Keep records whose callable, decorator, or identifier contains this text.")
    sub = parser.add_subparsers(dest="command")
    scan = sub.add_parser("scan", help="Discover contracts in source.")
    scan.add_argument("path")
    scan.set_defaults(func=_scan)
    inspect = sub.add_parser("inspect", help="Import a module and list runtime contracts.")
    inspect.add_argument("module")
    inspect.set_defaults(func=_inspect)
    validate = sub.add_parser("validate", help="Report definition problems.")
    validate.add_argument("path")
    validate.set_defaults(func=_validate)
    analyse = sub.add_parser("analyse", help="Analyse declarations.")
    analyse.add_argument("path")
    analyse.set_defaults(func=_analyse)
    docs = sub.add_parser("docs", help="Generate contract documentation.")
    docs.add_argument("path")
    docs.set_defaults(func=_docs)
    manifest = sub.add_parser("manifest", help="Write a portable manifest.")
    manifest.add_argument("path")
    manifest.set_defaults(func=_manifest)
    compare = sub.add_parser("compare", help="Compare two manifests.")
    compare.add_argument("previous")
    compare.add_argument("current")
    compare.add_argument("--fail-on", default="")
    compare.set_defaults(func=_compare)
    coverage = sub.add_parser("coverage", help="Show a coverage report.")
    coverage.add_argument("report")
    coverage.add_argument("--minimum", type=float)
    coverage.set_defaults(func=_coverage)
    stats = sub.add_parser("stats", help="Show a statistics report.")
    stats.add_argument("report")
    stats.set_defaults(func=_stats)
    merge = sub.add_parser("merge", help="Merge compatible reports.")
    merge.add_argument("reports", nargs="+")
    merge.set_defaults(func=_merge)
    run = sub.add_parser("run", help="Run a Python program with a profile.")
    run.add_argument("--profile", default="full")
    run.add_argument("application", nargs=argparse.REMAINDER)
    run.set_defaults(func=_run)
    return parser


def _emit(args: argparse.Namespace, text: str) -> int:
    if args.quiet:
        return 0
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


def _scan(args: argparse.Namespace) -> int:
    found = _filter(_declarations(args.path), args.filter)
    if args.format == "json":
        return _emit(args, json.dumps(found, indent=2))
    lines = []
    for item in found:
        if not item.get("decorator"):
            continue
        text = f"{item.get('file')}:{item.get('line')} {item.get('decorator')} {item.get('callable')}"
        if args.verbose:
            text = f"{text} {item.get('identifier', '')} {item.get('predicate', '')}".rstrip()
        lines.append(_paint(text, "36", args))
    return _emit(args, "\n".join(lines))


def _inspect(args: argparse.Namespace) -> int:
    found = runtime_discover(args.module)
    return _emit(args, json.dumps(found, indent=2))


def _validate(args: argparse.Namespace) -> int:
    findings = [item for item in analyse_declarations(_declarations(args.path)) if item["severity"] == "error"]
    findings = _filter(findings, args.filter)
    _emit(args, _render_findings(findings, args))
    return 3 if findings else 0


def _analyse(args: argparse.Namespace) -> int:
    findings = _filter(analyse_declarations(_declarations(args.path)), args.filter)
    _emit(args, _render_findings(findings, args))
    return 4 if any(item["severity"] == "error" for item in findings) else 0


def _docs(args: argparse.Namespace) -> int:
    style = "markdown" if args.format == "text" else args.format
    return _emit(args, render_documentation(_filter(_declarations(args.path), args.filter), style))


def _manifest(args: argparse.Namespace) -> int:
    manifest = build_manifest(_declarations(args.path), package=args.path)
    return _emit(args, dump_manifest(manifest))


def _compare(args: argparse.Namespace) -> int:
    previous = load_manifest(_read_text(args.previous))
    current = load_manifest(_read_text(args.current))
    changes = compare_manifests(previous, current)
    _emit(args, json.dumps(changes, indent=2))
    blocked = {item.strip() for item in args.fail_on.split(",") if item.strip()}
    if blocked and any(item["classification"] in blocked for item in changes):
        return 8
    return 0


def _coverage(args: argparse.Namespace) -> int:
    report = json.loads(_read_text(args.report))
    if args.minimum is not None:
        report["minimum"] = args.minimum
        ratio = float(report.get("ratio", 0))
        report["meets_minimum"] = ratio >= args.minimum
    if args.format == "csv" and args.output:
        write_coverage_csv(report, Path(args.output))
        return 7 if report.get("meets_minimum") is False else 0
    if args.format in {"markdown", "html", "text"}:
        _emit(args, render_coverage(report, args.format))
        return 7 if report.get("meets_minimum") is False else 0
    _emit(args, json.dumps(report, indent=2))
    return 7 if report.get("meets_minimum") is False else 0


def _stats(args: argparse.Namespace) -> int:
    report = json.loads(_read_text(args.report))
    if args.format == "json":
        return _emit(args, json.dumps(report, indent=2, sort_keys=True))
    return _emit(args, _render_statistics(report))


def _merge(args: argparse.Namespace) -> int:
    reports = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.reports]
    return _emit(args, json.dumps(merge_reports(*reports), indent=2))


def _run(args: argparse.Namespace) -> int:
    application = list(args.application)
    if application[:1] == ["--"]:
        application = application[1:]
    if not application:
        print("contractkit run requires a program after --", file=sys.stderr)
        return 2
    environment = os.environ.copy()
    environment["CONTRACTKIT_PROFILE"] = args.profile
    if args.config:
        environment["CONTRACTKIT_CONFIG"] = args.config
    command = [sys.executable, *application] if application[0].endswith(".py") else application
    completed = subprocess.run(command, env=environment, check=False)
    return int(completed.returncode)


def _declarations(path: str) -> list[dict[str, object]]:
    if path == "-":
        return scan_source(sys.stdin.read(), "<stdin>")
    return scan_path(Path(path))


def _read_text(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8")


def _filter(items: list[dict[str, object]], text: str) -> list[dict[str, object]]:
    if not text:
        return items
    needle = text.casefold()
    kept = []
    for item in items:
        haystack = " ".join(str(item.get(key, "")) for key in ("callable", "decorator", "identifier", "owner", "code", "message"))
        if needle in haystack.casefold():
            kept.append(item)
    return kept


def _colour_enabled(args: argparse.Namespace) -> bool:
    if args.colour == "always":
        return True
    if args.colour == "never" or args.quiet:
        return False
    return sys.stdout.isatty()


def _paint(text: str, code: str, args: argparse.Namespace) -> str:
    if not _colour_enabled(args):
        return text
    return f"\033[{code}m{text}\033[0m"


def _render_findings(findings: list[dict[str, object]], args: argparse.Namespace) -> str:
    if args.format == "json":
        return json.dumps(findings, indent=2)
    lines = []
    colours = {"error": "31", "warning": "33", "info": "36"}
    for item in findings:
        text = f"{item.get('severity')}: {item.get('message')}"
        if args.verbose:
            text = f"{text} [{item.get('code')}] {item.get('file', '')}".rstrip()
        lines.append(_paint(text, colours.get(str(item.get("severity")), "0"), args))
    return "\n".join(lines)


def _render_statistics(report: dict[str, object]) -> str:
    lines = ["counters"]
    counters = report.get("counters", {})
    if isinstance(counters, dict):
        for key in sorted(counters):
            lines.append(f"  {key}: {counters[key]}")
    durations = report.get("durations", {})
    if isinstance(durations, dict) and durations:
        lines.append("durations")
        for key in sorted(durations):
            summary = durations[key]
            if isinstance(summary, dict):
                lines.append(f"  {key}: min {summary.get('minimum')} max {summary.get('maximum')} average {summary.get('average')}")
    for dimension in ("by_contract", "by_category", "by_callable", "by_class", "by_module"):
        section = report.get(dimension, {})
        if not isinstance(section, dict) or not section:
            continue
        lines.append(dimension)
        for key in sorted(section):
            lines.append(f"  {key}: {section[key]}")
    return "\n".join(lines)


def _unused() -> dict[str, object]:
    """Keep report helpers referenced for packaging tools that scan the module."""
    return {"statistics": statistics_report(), "coverage": coverage_report()}


if __name__ == "__main__":
    raise SystemExit(main())
