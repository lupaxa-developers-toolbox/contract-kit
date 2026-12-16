"""Behavioural checks for the contract engine."""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path

import pytest

from lupaxa.contract_kit import (
    attach,
    capture,
    check,
    clear_scope,
    configure_scope,
    custom_profile,
    effective_configuration,
    enforcement,
    ensures,
    ensures_on_error,
    export_collection,
    invariant,
    load_collection,
    lookup_identifier,
    modifies,
    raises,
    receives,
    register_collection,
    register_extension,
    requires,
    resolve_predicate,
    unchanged,
    unregister,
    unregister_extension,
    validate_invariants,
    yields,
)
from lupaxa.contract_kit.cli import main
from lupaxa.contract_kit.config import set_config_path
from lupaxa.contract_kit.engine import collected_violations, coverage_snapshot, reset_coverage, reset_statistics, reset_violations, statistics_snapshot
from lupaxa.contract_kit.errors import (
    CaptureError,
    ExceptionContractViolation,
    InvariantViolation,
    PostconditionViolation,
    PreconditionViolation,
    ReceiveViolation,
    StateModificationViolation,
    YieldViolation,
)
from lupaxa.contract_kit.model import Contract, ContractCollection, Violation
from lupaxa.contract_kit.reports import analyse_declarations, build_manifest, compare_manifests, format_violation, load_manifest, merge_reports, render_coverage, render_documentation
from lupaxa.contract_kit.stdlib import between, integer, positive
from lupaxa.contract_kit.testing import expect_success, expect_violation


def test_precondition_blocks_and_postcondition_checks_result() -> None:
    @requires(lambda amount: amount > 0, identifier="positive-amount")
    @ensures(lambda result: result >= 0)
    def process(amount: int) -> int:
        return amount

    assert process(3) == 3
    with pytest.raises(PreconditionViolation):
        process(0)


def test_truthy_uses_builtin_bool() -> None:
    from lupaxa.contract_kit.stdlib import truthy

    @requires(truthy())
    def label(value: object) -> object:
        return value

    assert label("ok") == "ok"
    with pytest.raises(PreconditionViolation):
        label(0)


def test_disabled_profile_skips_checks() -> None:
    @requires(lambda amount: amount > 0)
    def process(amount: int) -> int:
        return amount

    with enforcement("disabled"):
        assert process(-1) == -1


def _length(items: list[int]) -> int:
    return len(items)


def test_capture_and_multiple_postconditions() -> None:
    @capture("length", _length)
    @ensures(lambda items, old: len(items) == old.length + 1)
    def append_item(items: list[int], item: int) -> None:
        items.append(item)

    values = [1]
    append_item(values, 2)
    assert values == [1, 2]


def test_exception_contract_keeps_the_original() -> None:
    @raises(ValueError)
    def parse(text: str) -> int:
        if text == "bad":
            raise RuntimeError("nope")
        if text == "missing":
            raise ValueError("missing")
        return int(text)

    with pytest.raises(ValueError, match="missing"):
        parse("missing")
    with pytest.raises(ExceptionContractViolation) as caught:
        parse("bad")
    assert isinstance(caught.value.violation.original_exception, RuntimeError)


def test_exceptional_postcondition() -> None:
    class Account:
        def __init__(self) -> None:
            self.balance = 5

        @capture("balance", lambda self: self.balance)
        @ensures_on_error(lambda self, old: self.balance == old.balance)
        def withdraw(self, amount: int) -> None:
            self.balance -= amount
            self.balance += amount
            raise RuntimeError("failed")

    account = Account()
    with pytest.raises(RuntimeError):
        account.withdraw(1)


def test_invariant_and_nested_suppression() -> None:
    @invariant(lambda self: self.value >= 0)
    class Counter:
        def __init__(self) -> None:
            self.value = 0

        def add(self, amount: int) -> None:
            self.value += amount

        def temporary(self) -> None:
            self.value = -1
            self.value = 1

        def nested(self) -> None:
            self._inner()
            self.value = 1

        def _inner(self) -> None:
            self.value = -1

    counter = Counter()
    counter.add(2)
    counter.temporary()
    counter.nested()
    validate_invariants(counter)
    with pytest.raises(InvariantViolation):
        counter.add(-5)


def test_inheritance_weakens_preconditions() -> None:
    class Base:
        @requires(lambda self, value: value > 0)
        def scale(self, value: int) -> int:
            return value

    class Child(Base):
        @requires(lambda self, value: value > 10)
        @ensures(lambda result: result % 2 == 0)
        def scale(self, value: int) -> int:
            return value * 2

    assert Child().scale(1) == 2
    with pytest.raises(PreconditionViolation):
        Child().scale(0)


def test_composition_and_reusable_contracts() -> None:
    port = integer() & between(1, 65535)

    @requires(port, argument="number", identifier="valid-port")
    def listen(number: int) -> int:
        return number

    assert listen(80) == 80
    with pytest.raises(PreconditionViolation):
        listen(0)


def test_conditional_contract_skips() -> None:
    @ensures(lambda result: result > 0, when=lambda value: value > 0, identifier="positive-result")
    def transform(value: int) -> int:
        return value if value < 0 else 0

    assert transform(-3) == -3
    with pytest.raises(PostconditionViolation):
        transform(2)


def test_attach_does_not_change_the_original() -> None:
    def existing(value: int) -> int:
        return value

    checked = attach(existing, requires=positive())
    assert existing(-1) == -1
    with pytest.raises(PreconditionViolation):
        checked(-1)


def test_generator_yield_contract() -> None:
    @yields(lambda value: value >= 0)
    def numbers() -> object:
        yield 1
        yield -1

    generator = numbers()
    assert next(generator) == 1
    with pytest.raises(YieldViolation):
        next(generator)


def test_async_postcondition_sees_the_result() -> None:
    @ensures(lambda result: result == 3)
    async def add(left: int, right: int) -> int:
        return left + right

    assert asyncio.run(add(1, 2)) == 3


def test_unchanged_path() -> None:
    class Worker:
        def __init__(self) -> None:
            self.configuration = {"mode": "safe"}
            self.seen = 0

        @unchanged("self.configuration")
        def run(self) -> None:
            self.configuration = {"mode": "unsafe"}

    with pytest.raises(StateModificationViolation):
        Worker().run()


def test_expect_violation_helper() -> None:
    @requires(lambda amount: amount > 0, identifier="positive-amount-helper")
    def process(amount: int) -> int:
        return amount

    with expect_violation(phase="precondition", contract="positive-amount-helper"):
        process(-5)
    with expect_success():
        process(1)


def test_manifest_does_not_execute_and_compare_classifies_additions(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("@requires(lambda value: value > 0)\ndef grow(value):\n    return value\n", encoding="utf-8")
    later = tmp_path / "later.py"
    later.write_text("@requires(lambda value: value > 0)\n@ensures(lambda result: result > 0)\ndef grow(value):\n    return value\n", encoding="utf-8")
    from lupaxa.contract_kit.discover import scan_path

    before = build_manifest(scan_path(source))
    after = build_manifest(scan_path(later))
    loaded = load_manifest(json.dumps(before))
    assert loaded["format_version"] == "1"
    changes = compare_manifests(before, after)
    assert any(item["classification"] == "strengthened guarantee" for item in changes)


def test_cli_scan(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("@requires(lambda value: value > 0)\ndef grow(value):\n    return value\n", encoding="utf-8")
    assert main(["--quiet", "--format", "json", "scan", str(source)]) == 0


def test_modifies_reports_an_unnamed_attribute() -> None:
    class Account:
        def __init__(self) -> None:
            self.balance = 0
            self.opened = True

        @modifies("self.balance")
        def deposit(self, amount: int) -> None:
            self.balance += amount
            self.opened = False

    with pytest.raises(StateModificationViolation) as caught:
        Account().deposit(1)
    assert caught.value.violation.path == "self.opened"


def test_modifies_allows_the_named_path() -> None:
    class Account:
        def __init__(self) -> None:
            self.balance = 0
            self.opened = True

        @modifies("self.balance")
        def deposit(self, amount: int) -> None:
            self.balance += amount

    Account().deposit(1)


def test_class_level_invariant() -> None:
    @invariant(lambda cls: cls.limit > 0, scope="class")
    class Bucket:
        limit = 2

        @classmethod
        def tighten(cls) -> None:
            cls.limit = 0

    validate_invariants(Bucket)
    with pytest.raises(InvariantViolation):
        Bucket.tighten()
    Bucket.limit = 2


def test_exception_group_matches_leaf_types() -> None:
    @raises(ValueError)
    def grouped(kind: str) -> None:
        if kind == "bad":
            raise ExceptionGroup("bad", [RuntimeError("no")])
        raise ExceptionGroup("ok", [ValueError("yes")])

    with pytest.raises(ExceptionGroup):
        grouped("ok")
    with pytest.raises(ExceptionContractViolation):
        grouped("bad")


def test_generator_forwards_close_and_throw() -> None:
    seen: list[str] = []

    @yields(lambda value: isinstance(value, int))
    def numbers() -> object:
        try:
            yield 1
            yield 2
        finally:
            seen.append("closed")

    generator = numbers()
    assert next(generator) == 1
    generator.close()
    assert seen == ["closed"]
    again = numbers()
    assert next(again) == 1
    with pytest.raises(ValueError):
        again.throw(ValueError("stop"))


def test_scope_and_config_file(tmp_path: Path) -> None:
    @requires(lambda value: value > 0, identifier="scoped-value")
    def grow(value: int) -> int:
        return value

    key = f"{grow.__module__}:{grow.__qualname__}"
    configure_scope("callable", key, "disabled")
    try:
        assert grow(-1) == -1
        assert effective_configuration(grow)["source"] == "callable"
    finally:
        clear_scope("callable", key)
    with pytest.raises(PreconditionViolation):
        grow(-1)
    path = tmp_path / "contractkit.toml"
    path.write_text("[tool.contractkit]\nstatistics = true\ncoverage = true\nmax_repr = 40\nredact_names = ['password']\nimplicit_truth = true\n", encoding="utf-8")
    set_config_path(path)
    try:
        info = effective_configuration()
        assert info["statistics"] is True
        assert info["max_repr"] == 40
        assert info["redact_names"] == ["password"]
    finally:
        set_config_path(None)


def test_registry_and_collection_round_trip() -> None:
    @requires(lambda value: value > 0, identifier="registry-value")
    def grow(value: int) -> int:
        return value

    assert lookup_identifier("registry-value")
    unregister(grow)
    assert lookup_identifier("registry-value") == ()
    collection = ContractCollection("numbers", (positive(),), namespace="checks", version="1")
    register_collection(collection)
    loaded = load_collection(json.dumps(export_collection(collection)))
    assert loaded.name == "numbers"
    assert getattr(loaded.contracts[0], "predicate", None) is None


def test_analysis_compare_docs_and_coverage(tmp_path: Path) -> None:
    from lupaxa.contract_kit.discover import scan_path

    missing = tmp_path / "missing.py"
    missing.write_text('@ensures(lambda old: old.length == 1)\ndef grow(items):\n    """Grow the list."""\n    return items\n', encoding="utf-8")
    findings = analyse_declarations(scan_path(missing))
    assert any(item["code"] == "missing-capture" for item in findings)
    assert "Grow the list." in render_documentation(scan_path(missing))
    before = tmp_path / "before.py"
    before.write_text("@invariant(lambda self: self.value >= 0)\nclass Bucket:\n    pass\n", encoding="utf-8")
    after = tmp_path / "after.py"
    after.write_text("class Bucket:\n    pass\n", encoding="utf-8")
    removed = compare_manifests(build_manifest(scan_path(before)), build_manifest(scan_path(after)))
    assert any(item["classification"] == "breaking" for item in removed)
    wide = tmp_path / "wide.py"
    narrow = tmp_path / "narrow.py"
    wide.write_text("@requires(between(0, 10))\ndef limit(value):\n    return value\n", encoding="utf-8")
    narrow.write_text("@requires(between(0, 5))\ndef limit(value):\n    return value\n", encoding="utf-8")
    narrowed = compare_manifests(build_manifest(scan_path(wide)), build_manifest(scan_path(narrow)))
    assert any(item["classification"] == "breaking" for item in narrowed)
    report = {"format_version": "1", "discovered": 1, "evaluated": 1, "ratio": 1.0, "contracts": {"registry-value": {"pass": 1}}}
    assert "<table>" in render_coverage(report, "html")
    assert "| registry-value |" in render_coverage(report, "markdown")
    violation = Violation("x", "x", "precondition", "no", callable_name="grow", phase="precondition", profile="full")
    assert json.loads(format_violation(violation, "jsonl"))["category"] == "precondition"


def test_redaction_covers_result_old_paths_and_predicates() -> None:
    @capture("token", lambda token: token)
    @ensures(lambda result: False)
    def reveal(token: str) -> str:
        return token

    profile = custom_profile(redact_names=frozenset({"result"}), redact_paths=frozenset({"token"}), redact_predicate=lambda name, value: value == "hide-me")
    with enforcement(profile), pytest.raises(PostconditionViolation) as caught:
        reveal("hide-me")
    assert caught.value.violation.result == "***"
    assert caught.value.violation.old["token"] == "***"
    assert caught.value.violation.arguments["token"] == "***"


def test_capture_and_violation_limits() -> None:
    @capture("text", lambda text: text)
    @ensures(lambda result: True)
    def echo(text: str) -> str:
        return text

    with enforcement(custom_profile(max_capture=4)), pytest.raises(CaptureError):
        echo("too-long")

    @requires(lambda value: False)
    def fail(value: int) -> int:
        return value

    reset_violations()
    with enforcement(custom_profile(handler="collect", max_violations=1)):
        fail(1)
        fail(2)
    assert len(collected_violations()) == 1


def test_statistics_summarise_duration_and_callable() -> None:
    reset_statistics()

    @requires(lambda value: value > 0, identifier="stats-value")
    def grow(value: int) -> int:
        return value

    with enforcement(custom_profile(statistics=True)):
        assert grow(2) == 2
    snapshot = statistics_snapshot()
    durations = snapshot["durations"]
    assert isinstance(durations, dict)
    summary = next(iter(durations.values()))
    assert isinstance(summary, dict)
    assert "average" in summary
    assert snapshot["by_callable"]
    assert snapshot["by_category"]


def test_indexed_paths_and_attach_collection() -> None:
    class Box:
        def __init__(self) -> None:
            self.items = [1, 2]

        @unchanged("self.items[0]")
        def replace_first(self) -> None:
            self.items[0] = 9

        @modifies("self.items[0]")
        def replace_second(self) -> None:
            self.items[1] = 8

    with pytest.raises(StateModificationViolation):
        Box().replace_first()
    with pytest.raises(StateModificationViolation) as caught:
        Box().replace_second()
    assert caught.value.violation.path == "self.items[1]"

    def existing(value: int) -> int:
        return value

    checked = attach(existing, collection=ContractCollection("numbers", (positive(),)))
    assert checked(2) == 2
    with pytest.raises(PreconditionViolation):
        checked(0)
    assert existing(0) == 0


def test_extensions_are_invoked() -> None:
    register_extension("predicate", "at-least", lambda bound: Contract(lambda value: value >= bound, "precondition", name="at-least"))
    register_extension("formatter", "demo", type("Formatter", (), {"render": staticmethod(lambda violation, style: f"demo:{violation.category}" if style == "demo" else None)})())
    register_extension("analysis", "plugin", type("Plugin", (), {"analyse": staticmethod(lambda declarations: [{"severity": "warning", "code": "plugin", "message": "from-plugin"}])})())
    try:
        built = resolve_predicate("at-least", 3)
        assert isinstance(built, Contract)
        assert callable(built.predicate)
        assert built.predicate(3) is True

        @requires(built)
        def limited(value: int) -> int:
            return value

        with pytest.raises(PreconditionViolation):
            limited(2)
        sample = Violation("x", "x", "precondition", "no")
        assert format_violation(sample, "demo") == "demo:precondition"
        assert any(item["code"] == "plugin" for item in analyse_declarations([]))
    finally:
        unregister_extension("predicate", "at-least")
        unregister_extension("formatter", "demo")
        unregister_extension("analysis", "plugin")


def test_docs_include_inherited_contracts_and_cli_filters(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    from lupaxa.contract_kit.discover import scan_source

    source = "class Base:\n    @requires(lambda self, value: value > 0)\n    def scale(self, value):\n        return value\n\nclass Child(Base):\n    def scale(self, value):\n        return value\n"
    rendered = render_documentation(scan_source(source))
    assert "Child.scale" in rendered
    assert "(inherited)" in rendered
    path = tmp_path / "sample.py"
    path.write_text("@requires(lambda value: value > 0)\ndef grow(value):\n    return value\n\n@requires(lambda value: value < 0)\ndef shrink(value):\n    return value\n", encoding="utf-8")
    assert main(["--colour", "always", "--verbose", "--filter", "grow", "scan", str(path)]) == 0
    output = capsys.readouterr().out
    assert "grow" in output
    assert "shrink" not in output
    assert "\033[36m" in output
    monkeypatch.setattr(sys, "stdin", io.StringIO(path.read_text(encoding="utf-8")))
    assert main(["--colour", "never", "--quiet", "scan", "-"]) == 0


def test_rendered_violation_includes_observed_values() -> None:
    @ensures(lambda result: False, identifier="show-values")
    def reveal(token: str) -> str:
        return token

    with pytest.raises(PostconditionViolation) as caught:
        reveal("secret")
    payload = json.loads(format_violation(caught.value.violation, "json"))
    assert payload["arguments"]["token"] == "secret"
    assert payload["result"] == "secret"
    assert "result: secret" in format_violation(caught.value.violation, "text")


def test_merge_keeps_durations_and_breakdowns() -> None:
    grow = {"count": 1, "minimum": 1.0, "maximum": 1.0, "average": 1.0, "total": 1.0}
    longer = {"count": 1, "minimum": 3.0, "maximum": 3.0, "average": 3.0, "total": 3.0}
    left: dict[str, object] = {"format_version": "1", "counters": {"passed": 1}, "durations": {"grow": grow}, "by_callable": {"grow": {"passed": 1}}}
    right: dict[str, object] = {"format_version": "1", "counters": {"passed": 1}, "durations": {"grow": longer}, "by_callable": {"grow": {"passed": 2}}}
    merged = merge_reports(left, right)
    durations = merged["durations"]
    breakdown = merged["by_callable"]
    assert isinstance(durations, dict)
    assert isinstance(breakdown, dict)
    summary = durations["grow"]
    assert isinstance(summary, dict)
    assert summary["average"] == 2.0
    assert breakdown["grow"]["passed"] == 3


def test_coverage_records_inactive_and_short_circuit() -> None:
    reset_coverage()

    @requires(lambda value: value > 0, when=lambda value: False, identifier="inactive-value")
    def skipped(value: int) -> int:
        return value

    later = Contract(lambda value: True, "precondition", identifier="later-part")

    @requires(positive() & later)
    def grow(value: int) -> int:
        return value

    with enforcement(custom_profile(coverage=True)):
        assert skipped(1) == 1
        with pytest.raises(PreconditionViolation):
            grow(-1)
    snapshot = coverage_snapshot()
    assert snapshot["inactive-value"]["inactive"] == 1
    assert snapshot["later-part"]["short-circuit"] == 1


def test_check_block_and_received_values() -> None:
    entered = False
    with pytest.raises(PreconditionViolation), check(positive(), value=-1):
        entered = True
    assert entered is False
    with check(Contract(lambda result: result == 2, "postcondition")) as outcome:
        outcome["result"] = 2

    @receives(lambda value: value > 0)
    def seq():
        received = yield 1
        yield received

    generator = seq()
    assert next(generator) == 1
    with pytest.raises(ReceiveViolation):
        generator.send(-1)


def test_pytest_and_sphinx_hooks(tmp_path: Path) -> None:
    from lupaxa.contract_kit import pytest_plugin
    from lupaxa.contract_kit.sphinx_ext import contract_documentation, setup

    assert callable(pytest_plugin.expect_violation)
    assert callable(pytest_plugin.expect_success)
    source = tmp_path / "sample.py"
    source.write_text("@requires(lambda value: value > 0)\ndef grow(value):\n    '''Grow a value.'''\n    return value\n", encoding="utf-8")
    assert "grow" in contract_documentation(str(source))

    class Application:
        def __init__(self) -> None:
            self.names: list[str] = []

        def add_directive(self, name: str, directive: object) -> None:
            self.names.append(name)

    application = Application()
    assert setup(application)["parallel_read_safe"] is True
    assert application.names == ["contractkit"]
