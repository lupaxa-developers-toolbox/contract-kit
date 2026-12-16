"""Diagnostics, manifests, documentation, analysis, and compatibility reports.

Manifests record predicate source as text. Loading a manifest does not execute it.
A predicate whose source differs is ``unknown`` unless a supported rule applies.
Removing an invariant is ``breaking``. A narrower ``between`` precondition is ``breaking``.
ContractKit does not solve arbitrary predicate satisfiability.
"""

from __future__ import annotations

import ast
import csv
import json
import re
from pathlib import Path

from lupaxa.contract_kit.discover import scan_path
from lupaxa.contract_kit.engine import active_profile, coverage_snapshot, inspect_contracts, registered_extensions, statistics_snapshot
from lupaxa.contract_kit.model import Contract, Violation, predicate_source
from lupaxa.contract_kit.version import __version__

FORMAT_VERSION = "1"


def format_violation(violation: Violation, style: str = "text") -> str:
    """Render one violation as text, compact text, JSON, or one JSON Lines record.

    A registered ``formatter`` extension can render a style by returning text from ``render``.
    Returning ``None`` keeps the built-in rendering.
    """
    for record in _extension_records("formatter"):
        render = getattr(record, "render", None)
        if not callable(render):
            continue
        rendered = render(violation, style)
        if isinstance(rendered, str):
            return rendered
    if style in {"json", "jsonl"}:
        payload = {
            "identifier": violation.identifier,
            "name": violation.name,
            "category": violation.category,
            "message": violation.message,
            "severity": violation.severity,
            "error_code": violation.error_code,
            "callable": violation.callable_name,
            "phase": violation.phase,
            "profile": violation.profile,
            "path": violation.path,
            "arguments": _jsonable(violation.arguments),
            "result": _jsonable(violation.result),
            "old": _jsonable(violation.old),
            "expected": _jsonable(violation.expected),
            "actual": _jsonable(violation.actual),
        }
        return json.dumps(payload, sort_keys=True)
    if style == "compact":
        return f"{violation.category}: {violation.message}"
    lines = [f"{violation.category}: {violation.message}", f"callable: {violation.callable_name}", f"profile: {violation.profile}"]
    if violation.path:
        lines.append(f"path: {violation.path}")
    if violation.arguments:
        lines.append(f"arguments: {violation.arguments}")
    if violation.result is not None:
        lines.append(f"result: {violation.result}")
    if violation.old:
        lines.append(f"old: {violation.old}")
    if violation.expected is not None:
        lines.append(f"expected: {violation.expected}")
    if violation.actual is not None:
        lines.append(f"actual: {violation.actual}")
    if violation.original_exception is not None:
        lines.append(f"exception: {type(violation.original_exception).__name__}: {violation.original_exception}")
    return "\n".join(lines)


def build_manifest(declarations: list[dict[str, object]], *, package: str = "", package_version: str = "") -> dict[str, object]:
    """Build a portable manifest. Predicate fields are source text, not code objects."""
    contracts = []
    selected = [item for item in declarations if item.get("decorator")]
    for item in sorted(selected, key=lambda entry: (str(entry.get("file", "")), str(entry.get("callable", "")), _line_number(entry))):
        contracts.append(
            {
                "callable": item.get("callable", ""),
                "category": item.get("decorator", ""),
                "predicate": item.get("predicate") or item.get("source", "<unresolved>"),
                "source": item.get("source", ""),
                "identifier": item.get("identifier", ""),
                "description": item.get("description", ""),
                "signature": item.get("signature", ""),
                "docstring": item.get("docstring", ""),
                "line": item.get("line", 0),
                "file": item.get("file", ""),
                "unresolved": bool(item.get("unresolved")),
            }
        )
    return {
        "format_version": FORMAT_VERSION,
        "contractkit": __version__,
        "package": package,
        "package_version": package_version,
        "contracts": contracts,
    }


def dump_manifest(manifest: dict[str, object]) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True) + "\n"


def load_manifest(text: str) -> dict[str, object]:
    """Parse a manifest. The payload is data. Nothing in it is executed."""
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("format_version") != FORMAT_VERSION:
        raise ValueError("Incompatible contract manifest.")
    return data


def compare_manifests(previous: dict[str, object], current: dict[str, object]) -> list[dict[str, object]]:
    """Classify detectable contract changes. Contracts are paired by callable, category, and order.

    A line move does not look like a removal. Arbitrary predicate edits stay ``unknown``.
    A removed invariant, and a narrower ``between`` precondition, are ``breaking``.
    """
    old_groups = _grouped(_items(previous))
    new_groups = _grouped(_items(current))
    changes: list[dict[str, object]] = []
    for key in sorted(set(old_groups) | set(new_groups)):
        before_items = old_groups.get(key, [])
        after_items = new_groups.get(key, [])
        for index in range(max(len(before_items), len(after_items))):
            before = before_items[index] if index < len(before_items) else None
            after = after_items[index] if index < len(after_items) else None
            label = f"{key[0]}:{key[1]}:{index}"
            if before is None and after is not None:
                changes.append(_change(label, before, after, "added", _added_class(key[1])))
            elif after is None and before is not None:
                changes.append(_change(label, before, after, "removed", _removed_class(key[1])))
            elif before is not None and after is not None and not _same_contract(before, after):
                changes.append(_change(label, before, after, "modified", _modified_class(before, after)))
    return changes


def analyse_declarations(declarations: list[dict[str, object]]) -> list[dict[str, object]]:
    """Report definition problems that static source can confirm.

    Satisfiability of an arbitrary predicate is reported as a limit, not a failure.
    """
    findings: list[dict[str, object]] = []
    seen: dict[tuple[str, str], str] = {}
    grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
    for item in declarations:
        if not item.get("decorator"):
            continue
        grouped.setdefault((str(item.get("file", "")), str(item.get("callable", ""))), []).append(item)
        if item.get("unresolved"):
            findings.append({"severity": "warning", "code": "unresolved", "message": f"Unresolved decorator on {item.get('callable')}", "file": item.get("file")})
        identity = str(item.get("identifier") or "")
        if identity:
            key = (str(item.get("file", "")), identity)
            if key in seen:
                findings.append({"severity": "error", "code": "duplicate-identifier", "message": f"Duplicate identifier {identity}", "file": item.get("file")})
            seen[key] = identity
        if item.get("strengthen") and item.get("decorator") == "requires":
            findings.append({"severity": "warning", "code": "stronger-precondition", "message": f"{item.get('callable')} strengthens a precondition", "file": item.get("file")})
        when = str(item.get("when") or "")
        if when in {"False", "lambda: False"}:
            findings.append({"severity": "warning", "code": "unreachable", "message": f"{item.get('callable')} has an activation condition that is constantly false", "file": item.get("file")})
    for items in grouped.values():
        findings.extend(_callable_findings(items))
    for plugin in _extension_records("analysis"):
        analyse = getattr(plugin, "analyse", None)
        if not callable(analyse):
            continue
        extra = analyse(declarations)
        if isinstance(extra, list):
            findings.extend(item for item in extra if isinstance(item, dict))
    findings.append({"severity": "info", "code": "analysis-limit", "message": "Predicate satisfiability is not decided for arbitrary Python."})
    return _limit_report(findings)


def render_documentation(declarations: list[dict[str, object]], style: str = "markdown") -> str:
    """Render contract documentation from signatures, docstrings, predicate source, and inherited contracts."""
    if style == "json":
        return json.dumps(declarations, indent=2, sort_keys=True)
    inherited = _inherited_declarations(declarations)
    grouped: dict[tuple[str, str, str], list[dict[str, object]]] = {}
    for item in declarations:
        if not item.get("decorator") and not inherited.get((str(item.get("owner") or ""), str(item.get("callable") or ""))):
            continue
        grouped.setdefault((str(item.get("file", "")), str(item.get("owner") or ""), str(item.get("callable", ""))), []).append(item)
    blocks: list[str] = []
    for (_file, owner, name), items in list(grouped.items())[: _report_limit() or None]:
        signature = str(items[0].get("signature") or "")
        docstring = str(items[0].get("docstring") or "")
        title = f"{owner}.{name}" if owner else name
        lines = [f"{title}{signature}" if style == "text" else f"### {title}{signature}", ""]
        if docstring:
            lines.append(docstring)
            lines.append("")
        for item in items:
            if not item.get("decorator"):
                continue
            _append_contract(lines, item, "declared")
        for item in inherited.get((owner, name), []):
            _append_contract(lines, item, "inherited")
        blocks.append("\n".join(lines))
    text = "\n".join(blocks)
    if style == "html":
        return "".join(f"<section><pre>{block}</pre></section>" for block in blocks)
    if style == "rst":
        return text.replace("### ", "")
    return text


def coverage_report(snapshot: dict[str, dict[str, int]] | None = None, *, minimum: float | None = None) -> dict[str, object]:
    """Coverage uses evaluated contracts as the numerator and discovered rows as the denominator."""
    data = snapshot if snapshot is not None else coverage_snapshot()
    discovered = len(data)
    counted = ("pass", "fail", "skipped", "inactive", "short-circuit", "error")
    evaluated = sum(1 for row in data.values() if any(row.get(status, 0) for status in counted))
    ratio = (evaluated / discovered) if discovered else 1.0
    report: dict[str, object] = {"format_version": FORMAT_VERSION, "discovered": discovered, "evaluated": evaluated, "ratio": ratio, "contracts": data}
    if minimum is not None:
        report["minimum"] = minimum
        report["meets_minimum"] = ratio >= minimum
    return report


def render_coverage(report: dict[str, object], style: str = "text") -> str:
    """Render a coverage report as text, Markdown, HTML, or JSON."""
    if style == "json":
        return json.dumps(report, indent=2, sort_keys=True)
    contracts = report.get("contracts", {})
    rows: list[tuple[str, str, str]] = []
    if isinstance(contracts, dict):
        for identifier in sorted(contracts):
            row = contracts[identifier]
            if isinstance(row, dict):
                for status in sorted(row):
                    rows.append((str(identifier), str(status), str(row[status])))
    summary = f"discovered {report.get('discovered', 0)}, evaluated {report.get('evaluated', 0)}, ratio {report.get('ratio', 0)}"
    if style == "html":
        body = "".join(f"<tr><td>{identifier}</td><td>{status}</td><td>{count}</td></tr>" for identifier, status, count in rows)
        return f"<p>{summary}</p><table><thead><tr><th>Contract</th><th>Status</th><th>Count</th></tr></thead><tbody>{body}</tbody></table>"
    if style == "markdown":
        lines = [summary, "", "| Contract | Status | Count |", "| --- | --- | --- |"]
        lines.extend(f"| {identifier} | {status} | {count} |" for identifier, status, count in rows)
        return "\n".join(lines) + "\n"
    lines = [summary]
    lines.extend(f"{identifier} {status} {count}" for identifier, status, count in rows)
    return "\n".join(lines) + "\n"


def statistics_report() -> dict[str, object]:
    snapshot = statistics_snapshot()
    return {"format_version": FORMAT_VERSION, **snapshot}


def merge_reports(*reports: dict[str, object]) -> dict[str, object]:
    """Merge coverage or statistics reports of the same format version."""
    if not reports:
        raise ValueError("Nothing to merge.")
    versions = {report.get("format_version") for report in reports}
    if versions != {FORMAT_VERSION}:
        raise ValueError("Incompatible report format.")
    if "contracts" in reports[0]:
        merged: dict[str, dict[str, int]] = {}
        for report in reports:
            contracts = report.get("contracts", {})
            if isinstance(contracts, dict):
                for identifier, row in contracts.items():
                    target = merged.setdefault(str(identifier), {})
                    if isinstance(row, dict):
                        for status, count in row.items():
                            target[str(status)] = target.get(str(status), 0) + int(count)
        return coverage_report(merged)
    counters: dict[str, int] = {}
    durations: dict[str, dict[str, float | int]] = {}
    for report in reports:
        values = report.get("counters", {})
        if isinstance(values, dict):
            for key, count in values.items():
                counters[str(key)] = counters.get(str(key), 0) + int(count)
        found = report.get("durations", {})
        if isinstance(found, dict):
            for key, summary in found.items():
                durations[str(key)] = _merge_duration(durations.get(str(key)), summary)
    merged_report: dict[str, object] = {"format_version": FORMAT_VERSION, "counters": counters, "durations": durations}
    for dimension in ("by_contract", "by_category", "by_callable", "by_class", "by_module"):
        merged_report[dimension] = _merge_breakdown(reports, dimension)
    return merged_report


def write_coverage_csv(report: dict[str, object], path: Path) -> None:
    contracts = report.get("contracts", {})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["identifier", "status", "count"])
        if isinstance(contracts, dict):
            for identifier in sorted(contracts):
                row = contracts[identifier]
                if isinstance(row, dict):
                    for status in sorted(row):
                        writer.writerow([identifier, status, row[status]])


def contract_record(func: object) -> dict[str, object]:
    inspected = inspect_contracts(func)
    declared: list[dict[str, object]] = []
    declared_contracts = inspected["declared"]
    if not isinstance(declared_contracts, (list, tuple)):
        return {"callable": inspected["callable"], "declared": declared}
    for contract in declared_contracts:
        if isinstance(contract, Contract):
            declared.append({"identifier": contract.identifier, "name": contract.name, "category": contract.category, "predicate": predicate_source(contract.predicate)})
    return {"callable": inspected["callable"], "declared": declared}


def scan_tree(path: Path) -> list[dict[str, object]]:
    return scan_path(path)


def _extension_records(kind: str) -> tuple[object, ...]:
    return registered_extensions(kind)


def _report_limit() -> int:
    return active_profile().max_report


def _limit_report(findings: list[dict[str, object]]) -> list[dict[str, object]]:
    limit = _report_limit()
    if limit and len(findings) > limit:
        return findings[:limit]
    return findings


def _append_contract(lines: list[str], item: dict[str, object], origin: str) -> None:
    label = "unresolved runtime definition" if item.get("unresolved") else "predicate source"
    body = str(item.get("predicate") or item.get("source") or "<unresolved>")
    description = str(item.get("description") or "")
    identifier = str(item.get("identifier") or "")
    title = f"{item.get('decorator')} ({origin})"
    if identifier:
        title = f"{title} {identifier}"
    lines.append(f"{title}: {label}")
    if description:
        lines.append(description)
    lines.append(body)
    lines.append("")


def _inherited_declarations(declarations: list[dict[str, object]]) -> dict[tuple[str, str], list[dict[str, object]]]:
    methods: dict[tuple[str, str], list[dict[str, object]]] = {}
    bases: dict[str, list[str]] = {}
    for item in declarations:
        raw_bases = item.get("bases")
        owner_name = str(item.get("callable")) if item.get("kind") == "ClassDef" else str(item.get("owner") or "")
        if owner_name and isinstance(raw_bases, list) and owner_name not in bases:
            bases[owner_name] = [str(name) for name in raw_bases]
        owner = str(item.get("owner") or "")
        if owner and item.get("decorator"):
            methods.setdefault((owner, str(item.get("callable"))), []).append(item)
    found: dict[tuple[str, str], list[dict[str, object]]] = {}
    owners = {str(item.get("owner") or "") for item in declarations if item.get("owner")}
    names = {str(item.get("callable") or "") for item in declarations if item.get("owner")}
    for owner in owners:
        for name in names:
            collected = _walk_bases(owner, name, bases, methods, set())
            if collected:
                found[(owner, name)] = collected
    return found


def _walk_bases(owner: str, name: str, bases: dict[str, list[str]], methods: dict[tuple[str, str], list[dict[str, object]]], seen: set[str]) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for base in bases.get(owner, []):
        if base in seen:
            continue
        seen.add(base)
        found.extend(methods.get((base, name), []))
        found.extend(_walk_bases(base, name, bases, methods, seen))
    return found


def _jsonable(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return repr(value)


def _duration_parts(summary: object) -> dict[str, float | int]:
    if isinstance(summary, list):
        numbers = [float(item) for item in summary]
        total = sum(numbers)
        count = len(numbers)
        if not count:
            return {"count": 0, "minimum": 0.0, "maximum": 0.0, "average": 0.0, "total": 0.0}
        return {"count": count, "minimum": min(numbers), "maximum": max(numbers), "average": total / count, "total": total}
    if isinstance(summary, dict):
        return {
            "count": int(summary.get("count", 0)),
            "minimum": float(summary.get("minimum", 0)),
            "maximum": float(summary.get("maximum", 0)),
            "average": float(summary.get("average", 0)),
            "total": float(summary.get("total", 0)),
        }
    return {"count": 0, "minimum": 0.0, "maximum": 0.0, "average": 0.0, "total": 0.0}


def _merge_duration(current: dict[str, float | int] | None, incoming: object) -> dict[str, float | int]:
    left = current or {"count": 0, "minimum": 0.0, "maximum": 0.0, "average": 0.0, "total": 0.0}
    right = _duration_parts(incoming)
    count = int(left["count"]) + int(right["count"])
    total = float(left["total"]) + float(right["total"])
    if count == 0:
        return {"count": 0, "minimum": 0.0, "maximum": 0.0, "average": 0.0, "total": 0.0}
    samples = [item for item in (left, right) if int(item["count"])]
    return {"count": count, "minimum": min(float(item["minimum"]) for item in samples), "maximum": max(float(item["maximum"]) for item in samples), "average": total / count, "total": total}


def _merge_breakdown(reports: tuple[dict[str, object], ...], dimension: str) -> dict[str, dict[str, int]]:
    merged: dict[str, dict[str, int]] = {}
    for report in reports:
        section = report.get(dimension, {})
        if not isinstance(section, dict):
            continue
        for name, counts in section.items():
            target = merged.setdefault(str(name), {})
            if isinstance(counts, dict):
                for counter, amount in counts.items():
                    target[str(counter)] = target.get(str(counter), 0) + int(amount)
    return merged


def _line_number(entry: dict[str, object]) -> int:
    raw = entry.get("line", 0)
    return raw if isinstance(raw, int) else 0


def _items(manifest: dict[str, object]) -> list[dict[str, object]]:
    contracts = manifest.get("contracts", [])
    if not isinstance(contracts, list):
        return []
    return [item for item in contracts if isinstance(item, dict)]


def _grouped(items: list[dict[str, object]]) -> dict[tuple[str, str], list[dict[str, object]]]:
    groups: dict[tuple[str, str], list[dict[str, object]]] = {}
    for item in items:
        groups.setdefault((str(item.get("callable")), str(item.get("category"))), []).append(item)
    return groups


def _same_contract(before: dict[str, object], after: dict[str, object]) -> bool:
    return before.get("predicate") == after.get("predicate") and before.get("source") == after.get("source")


def _interval(text: str) -> tuple[float, float] | None:
    match = re.search(r"between\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)", text)
    if match is None:
        return None
    return float(match.group(1)), float(match.group(2))


def _modified_class(before: dict[str, object], after: dict[str, object]) -> str:
    category = str(after.get("category") or "")
    old = _interval(str(before.get("predicate") or before.get("source") or ""))
    new = _interval(str(after.get("predicate") or after.get("source") or ""))
    if old is not None and new is not None and category in {"requires", "precondition"} and new != old:
        if new[0] >= old[0] and new[1] <= old[1]:
            return "breaking"
        if new[0] <= old[0] and new[1] >= old[1]:
            return "weakened obligation"
    return "unknown"


def _callable_findings(items: list[dict[str, object]]) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    captures = {str(item.get("capture_name")) for item in items if item.get("capture_name")}
    used: set[str] = set()
    requires_text: list[str] = []
    reserved = {"result", "old", "exception", "context", "yielded"}
    for item in items:
        predicate = str(item.get("predicate") or "")
        source = str(item.get("source") or "")
        used.update(re.findall(r"\bold\.([A-Za-z_]\w*)", predicate + " " + source))
        if item.get("decorator") == "requires":
            requires_text.append(predicate)
        if item.get("decorator") in {"requires", "ensures", "ensures_on_error", "yields", "receives"} and item.get("kind") != "ClassDef":
            findings.extend(_binding_findings(item, reserved))
        if item.get("decorator") in {"ensures", "ensures_on_error"}:
            for name in re.findall(r"\bold\.([A-Za-z_]\w*)", predicate + " " + source):
                if name not in captures:
                    findings.append({"severity": "error", "code": "missing-capture", "message": f"{item.get('callable')} uses old.{name} without a capture", "file": item.get("file")})
    for name in sorted(captures - used):
        findings.append({"severity": "warning", "code": "unused-capture", "message": f"Capture {name} is not used", "file": items[0].get("file")})
    combined = " ".join(requires_text)
    if "positive(" in combined and "negative(" in combined:
        findings.append({"severity": "warning", "code": "contradictory", "message": f"{items[0].get('callable')} requires both positive and negative", "file": items[0].get("file")})
    return findings


def _binding_findings(item: dict[str, object], reserved: set[str]) -> list[dict[str, object]]:
    predicate = str(item.get("predicate") or "")
    if not predicate.startswith("lambda"):
        return []
    try:
        expression = ast.parse(predicate, mode="eval")
    except SyntaxError:
        return [{"severity": "warning", "code": "unresolved", "message": f"Predicate on {item.get('callable')} could not be parsed", "file": item.get("file")}]
    lambda_node = expression.body
    if not isinstance(lambda_node, ast.Lambda):
        return []
    raw = item.get("parameters")
    parameters = set(raw) if isinstance(raw, list) else set()
    allowed = parameters | reserved
    if item.get("decorator") in {"yields", "receives"}:
        allowed.update({"value", "sent"})
    findings = []
    for argument in (*lambda_node.args.posonlyargs, *lambda_node.args.args, *lambda_node.args.kwonlyargs):
        if argument.arg not in allowed:
            message = f"{item.get('callable')} predicate parameter {argument.arg} is not a callable argument"
            findings.append({"severity": "error", "code": "invalid-binding", "message": message, "file": item.get("file")})
    return findings


def _change(key: str, before: dict[str, object] | None, after: dict[str, object] | None, kind: str, classification: str) -> dict[str, object]:
    return {"key": key, "change": kind, "classification": classification, "previous": before, "current": after, "reason": _reason(classification)}


def _added_class(category: str) -> str:
    if category in {"ensures", "postcondition", "invariant"}:
        return "strengthened guarantee"
    if category in {"requires", "precondition"}:
        return "potentially breaking"
    if category == "raises":
        return "potentially breaking"
    return "unknown"


def _removed_class(category: str) -> str:
    if category in {"invariant"}:
        return "breaking"
    if category in {"requires", "precondition"}:
        return "weakened obligation"
    if category in {"ensures", "postcondition"}:
        return "potentially breaking"
    return "unknown"


def _reason(classification: str) -> str:
    reasons = {
        "compatible": "No detectable behavioural change.",
        "potentially breaking": "Callers may observe a stronger obligation or a new failure mode.",
        "breaking": "A supported rule shows the previous contract no longer holds.",
        "strengthened guarantee": "The implementation declares an additional guarantee.",
        "weakened obligation": "Callers are subject to fewer restrictions.",
        "unknown": "The predicate text changed and semantic equivalence was not established.",
    }
    return reasons.get(classification, classification)
