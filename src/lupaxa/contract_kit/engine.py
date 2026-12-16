"""Runtime enforcement. Disabled profiles skip predicates, capture, and diagnostics."""

from __future__ import annotations

import contextlib
import copy
import functools
import inspect
import logging
import sys
import threading
import time
import uuid
import warnings
import weakref
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, cast

from lupaxa.contract_kit.config import configured_profile_name, read_pyproject
from lupaxa.contract_kit.errors import (
    VIOLATION_TYPES,
    AggregateViolation,
    CaptureError,
    ConfigurationError,
    ContractDefinitionError,
    ContractViolation,
    InvariantViolation,
    PredicateEvaluationError,
)
from lupaxa.contract_kit.model import (
    RESERVED,
    Composite,
    Contract,
    ContractCollection,
    ContractLike,
    Evaluation,
    OriginalState,
    PredicateResult,
    Violation,
    predicate_source,
    walk,
)

logger = logging.getLogger("contractkit")
_LOCK = threading.RLock()
_BY_CALLABLE: weakref.WeakKeyDictionary[Any, tuple[ContractLike, ...]] = weakref.WeakKeyDictionary()
_BY_IDENTITY: dict[tuple[str, str], str] = {}
_SCOPES: dict[tuple[str, str], Profile] = {}
_SCOPE_LEVELS = frozenset({"package", "module", "class", "callable", "contract"})
_EVENTS: dict[str, list[Callable[[dict[str, object]], None]]] = {}
_EXTENSIONS: dict[str, dict[str, object]] = {}
_GLOBAL: Profile | None = None
_PROFILE: ContextVar[Profile | None] = ContextVar("contractkit_profile", default=None)
_DEPTH: ContextVar[int] = ContextVar("contractkit_depth", default=0)
_ACTIVE: ContextVar[tuple[tuple[int, int], ...]] = ContextVar("contractkit_active_objects", default=())
_COLLECTED: ContextVar[tuple[Violation, ...]] = ContextVar("contractkit_collected", default=())
_STATS: dict[str, int] = {}
_DURATIONS: dict[str, list[float]] = {}
_BREAKDOWN: dict[str, dict[str, dict[str, int]]] = {}
_CONTEXT: ContextVar[dict[str, str] | None] = ContextVar("contractkit_stats_context", default=None)
_COVERAGE: dict[str, dict[str, int]] = {}
_MAX_DEPTH = 8


@dataclass(frozen=True)
class Profile:
    """One enforcement profile. Category ``None`` means every category."""

    name: str
    handler: str = "raise"
    categories: frozenset[str] | None = None
    production_only: bool = False
    capture: bool = True
    diagnostics: bool = True
    statistics: bool = False
    coverage: bool = False
    comprehensive: bool = False
    implicit_truth: bool = False
    reentrancy: str = "skip"
    redact_names: frozenset[str] = frozenset()
    redact_types: tuple[type, ...] = ()
    redact_paths: frozenset[str] = frozenset()
    redact_predicate: Callable[[str, object], bool] | None = None
    max_repr: int = 200
    max_capture: int = 0
    max_violations: int = 0
    max_report: int = 0
    callback: Callable[[Violation], None] | None = None


PROFILES: dict[str, Profile] = {
    "full": Profile("full"),
    "production": Profile("production", production_only=True),
    "monitor": Profile("monitor", handler="collect", statistics=True, coverage=True),
    "disabled": Profile("disabled", handler="continue", categories=frozenset(), capture=False, diagnostics=False),
}


def custom_profile(**changes: object) -> Profile:
    """Build a custom profile from the full profile plus the given fields."""
    return replace(PROFILES["full"], name="custom", **changes)  # type: ignore[arg-type]


def active_profile() -> Profile:
    selected = _PROFILE.get()
    if selected is not None:
        return selected
    if _GLOBAL is not None:
        return _GLOBAL
    name = configured_profile_name()
    if name not in PROFILES:
        raise ConfigurationError(f"Unknown enforcement profile {name!r}.")
    return _apply_file(PROFILES[name])


def configure_scope(level: str, name: str, profile: Profile | str) -> None:
    """Install a profile for one package, module, class, callable, or contract id."""
    if level not in _SCOPE_LEVELS:
        raise ConfigurationError(f"Unknown configuration scope {level!r}.")
    if not name:
        raise ConfigurationError("A configuration scope needs a name.")
    _SCOPES[(level, name)] = _resolve(profile)


def clear_scope(level: str, name: str) -> None:
    """Remove one scoped profile. Missing names are ignored."""
    _SCOPES.pop((level, name), None)


def effective_configuration(func: Callable[..., object] | None = None) -> dict[str, object]:
    """Return the profile that would apply, and the scope that selected it."""
    profile, source = _select_profile(func)
    return {
        "source": source,
        "name": profile.name,
        "handler": profile.handler,
        "statistics": profile.statistics,
        "coverage": profile.coverage,
        "implicit_truth": profile.implicit_truth,
        "max_repr": profile.max_repr,
        "max_capture": profile.max_capture,
        "max_violations": profile.max_violations,
        "max_report": profile.max_report,
        "redact_names": sorted(profile.redact_names),
        "redact_paths": sorted(profile.redact_paths),
        "diagnostics": profile.diagnostics,
        "capture": profile.capture,
    }


def set_profile(profile: Profile | str) -> None:
    """Replace the process default. A context manager still takes precedence."""
    global _GLOBAL
    _GLOBAL = _resolve(profile)


@contextmanager
def enforcement(profile: Profile | str) -> Iterator[Profile]:
    """Apply a profile until the block ends, including when it raises."""
    selected = _resolve(profile)
    token = _PROFILE.set(selected)
    _emit("configuration-changed", profile=selected.name)
    try:
        yield selected
    finally:
        _PROFILE.reset(token)


def _resolve(profile: Profile | str) -> Profile:
    if isinstance(profile, Profile):
        return profile
    if profile not in PROFILES:
        raise ConfigurationError(f"Unknown enforcement profile {profile!r}.")
    return PROFILES[profile]


def _apply_file(profile: Profile) -> Profile:
    """Copy file settings onto a built-in profile. Explicit profiles are left alone."""
    section = read_pyproject()
    changes: dict[str, object] = {}
    if "implicit_truth" in section:
        changes["implicit_truth"] = bool(section["implicit_truth"])
    if "statistics" in section:
        changes["statistics"] = bool(section["statistics"])
    if "coverage" in section:
        changes["coverage"] = bool(section["coverage"])
    if isinstance(section.get("max_repr"), int):
        changes["max_repr"] = section["max_repr"]
    names = section.get("redact_names")
    if isinstance(names, list):
        changes["redact_names"] = frozenset(str(item) for item in names)
    paths = section.get("redact_paths")
    if isinstance(paths, list):
        changes["redact_paths"] = frozenset(str(item) for item in paths)
    for key in ("max_capture", "max_violations", "max_report"):
        if isinstance(section.get(key), int):
            changes[key] = section[key]
    if not changes:
        return profile
    return replace(profile, **changes)  # type: ignore[arg-type]


def _select_profile(func: Callable[..., object] | None) -> tuple[Profile, str]:
    """Resolve precedence: invocation, callable, class, module, package, then configuration."""
    selected = _PROFILE.get()
    if selected is not None:
        return selected, "invocation"
    if func is not None:
        qualname = getattr(func, "__qualname__", "")
        module = getattr(func, "__module__", "") or ""
        package = module.partition(".")[0]
        class_name = qualname.split(".")[0] if "." in qualname else ""
        candidates = (
            ("callable", f"{module}:{qualname}" if module and qualname else ""),
            ("class", f"{module}:{class_name}" if module and class_name and class_name != qualname else ""),
            ("module", module),
            ("package", package),
        )
        for level, name in candidates:
            scoped = _SCOPES.get((level, name)) if name else None
            if scoped is not None:
                return scoped, level
    if _GLOBAL is not None:
        return _GLOBAL, "global"
    name = configured_profile_name()
    if name not in PROFILES:
        raise ConfigurationError(f"Unknown enforcement profile {name!r}.")
    return _apply_file(PROFILES[name]), "configuration"


def _profile_for_contract(profile: Profile, contract: ContractLike) -> Profile:
    if contract.identifier:
        scoped = _SCOPES.get(("contract", contract.identifier))
        if scoped is not None:
            return scoped
    return profile


def on(event: str, handler: Callable[[dict[str, object]], None]) -> None:
    _EVENTS.setdefault(event, []).append(handler)


def off(event: str, handler: Callable[[dict[str, object]], None]) -> None:
    handlers = _EVENTS.get(event, [])
    _EVENTS[event] = [item for item in handlers if item is not handler]


def register_extension(kind: str, name: str, extension: object, *, compatibility: str = "1") -> None:
    """Register an extension. Manifests never load extensions by themselves."""
    _EXTENSIONS.setdefault(kind, {})[name] = {"extension": extension, "compatibility": compatibility}


def registered_extensions(kind: str) -> tuple[object, ...]:
    """Return the extensions registered for ``kind``."""
    found: list[object] = []
    for record in _EXTENSIONS.get(kind, {}).values():
        if isinstance(record, dict):
            found.append(record.get("extension"))
    return tuple(found)


def extension(kind: str, name: str) -> object | None:
    found = _EXTENSIONS.get(kind, {}).get(name)
    if isinstance(found, dict):
        return found.get("extension")
    return None


def _emit(event: str, **payload: object) -> None:
    handlers = _EVENTS.get(event)
    if not handlers:
        return
    body = {"event": event, **payload}
    for handler in handlers:
        try:
            handler(body)
        except Exception as exc:
            logger.exception("ContractKit hook %s failed", event)
            body["hook_error"] = exc


def collected_violations() -> tuple[Violation, ...]:
    return _COLLECTED.get()


def reset_violations() -> None:
    """Drop violations collected in the current context."""
    _COLLECTED.set(())


def reset_statistics() -> None:
    _STATS.clear()
    _DURATIONS.clear()
    _BREAKDOWN.clear()


def statistics_snapshot() -> dict[str, object]:
    """Return counters, duration summaries, and totals by contract, callable, class, and module."""
    durations = {key: _duration_summary(values) for key, values in _DURATIONS.items()}
    return {
        "counters": dict(_STATS),
        "durations": durations,
        "by_contract": _copy_breakdown("contract"),
        "by_category": _copy_breakdown("category"),
        "by_callable": _copy_breakdown("callable"),
        "by_class": _copy_breakdown("class"),
        "by_module": _copy_breakdown("module"),
    }


def _duration_summary(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "minimum": 0.0, "maximum": 0.0, "average": 0.0, "total": 0.0}
    total = sum(values)
    return {"count": len(values), "minimum": min(values), "maximum": max(values), "average": total / len(values), "total": total}


def _copy_breakdown(dimension: str) -> dict[str, dict[str, int]]:
    return {key: dict(counts) for key, counts in _BREAKDOWN.get(dimension, {}).items()}


def reset_coverage() -> None:
    _COVERAGE.clear()


def coverage_snapshot() -> dict[str, dict[str, int]]:
    return {key: dict(value) for key, value in _COVERAGE.items()}


def _bump(name: str, amount: int = 1, *, contract: str = "", category: str = "") -> None:
    _STATS[name] = _STATS.get(name, 0) + amount
    context = _CONTEXT.get() or {}
    dimensions = {"contract": contract, "category": category, "callable": context.get("callable", ""), "class": context.get("class", ""), "module": context.get("module", "")}
    for dimension, key in dimensions.items():
        if not key:
            continue
        bucket = _BREAKDOWN.setdefault(dimension, {}).setdefault(key, {})
        bucket[name] = bucket.get(name, 0) + amount


def _push_context(original: Callable[..., object]) -> Token[dict[str, str] | None]:
    qualname = getattr(original, "__qualname__", "")
    module = getattr(original, "__module__", "") or ""
    class_name = qualname.split(".")[0] if "." in qualname else ""
    return _CONTEXT.set({"callable": qualname, "class": class_name, "module": module})


def _finish_context(call: _Call | None) -> None:
    if call is None or call.context_token is None:
        return
    _CONTEXT.reset(call.context_token)
    call.context_token = None


def _cover(identifier: str, status: str) -> None:
    if not active_profile().coverage:
        return
    row = _COVERAGE.setdefault(identifier, {})
    row[status] = row.get(status, 0) + 1


def _enabled(profile: Profile, contract: ContractLike) -> bool:
    profile = _profile_for_contract(profile, contract)
    if contract.mandatory:
        return True
    if profile.name == "disabled" or profile.categories == frozenset():
        return False
    if profile.categories is not None and contract.category not in profile.categories:
        return False
    return not (profile.production_only and "production" not in contract.tags)


def call_predicate(contract: Contract, values: dict[str, object]) -> PredicateResult:
    """Evaluate one predicate. Non-Boolean results are errors unless implicit truth is on."""
    if contract.predicate is None:
        return PredicateResult(True, detail="no predicate")
    profile = active_profile()
    depth = _DEPTH.get()
    if depth > 0 and profile.reentrancy == "skip":
        _cover(contract.identifier or contract.name, "skipped")
        return PredicateResult(True, detail="skipped-reentrant")
    if depth >= _MAX_DEPTH:
        raise ContractDefinitionError("Predicate re-entrancy exceeded the configured limit.")
    token = _DEPTH.set(depth + 1)
    started = time.perf_counter()
    try:
        try:
            outcome = _invoke_predicate(contract, values)
        except ContractDefinitionError:
            raise
        except Exception as exc:
            raise PredicateEvaluationError(f"Predicate {contract.name or contract.identifier} raised.") from exc
        if isinstance(outcome, PredicateResult):
            return outcome
        if isinstance(outcome, bool):
            return PredicateResult(outcome)
        if profile.implicit_truth:
            return PredicateResult(bool(outcome))
        raise PredicateEvaluationError(f"Predicate {contract.name or contract.identifier} returned {type(outcome).__name__}, not a Boolean.")
    finally:
        elapsed = time.perf_counter() - started
        if profile.statistics:
            _bump("evaluations", contract=contract.identifier or contract.name, category=contract.category)
            _DURATIONS.setdefault(contract.identifier or contract.name or "predicate", []).append(elapsed)
        _DEPTH.reset(token)


def _signature(func: Callable[..., object]) -> inspect.Signature | None:
    """Return a signature, or None when this Python cannot inspect the callable."""
    try:
        return inspect.signature(func)
    except (TypeError, ValueError):
        return None


def _single_argument(contract: Contract) -> str:
    """Callable argument a signature-less predicate receives. Builtins such as ``bool`` have no signature on 3.11 and 3.12."""
    if contract.argument:
        return contract.argument
    if contract.arguments:
        return contract.arguments[0][1]
    return "value"


def _invoke_predicate(contract: Contract, values: dict[str, object]) -> object:
    predicate = contract.predicate
    assert predicate is not None
    signature = _signature(predicate)
    if signature is None:
        source = _single_argument(contract)
        if source not in values:
            raise ContractDefinitionError(f"Predicate parameter {source!r} is not bound.")
        return predicate(values[source])
    mapping = dict(contract.arguments)
    parameters = [parameter for parameter in signature.parameters.values() if parameter.kind in {parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY}]
    if contract.argument and parameters:
        mapping.setdefault(parameters[0].name, contract.argument)
    positional: list[object] = []
    arguments: dict[str, object] = {}
    for parameter in signature.parameters.values():
        if parameter.kind in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}:
            continue
        source = mapping.get(parameter.name, parameter.name)
        if parameter.kind == parameter.POSITIONAL_ONLY:
            if source in values:
                positional.append(values[source])
            elif "value" in values:
                positional.append(values["value"])
            elif parameter.default is inspect.Parameter.empty:
                raise ContractDefinitionError(f"Predicate parameter {parameter.name!r} is not bound.")
            continue
        if source in values:
            arguments[parameter.name] = values[source]
        elif parameter.default is not inspect.Parameter.empty:
            continue
        else:
            raise ContractDefinitionError(f"Predicate parameter {parameter.name!r} is not bound.")
    if any(parameter.kind == parameter.VAR_KEYWORD for parameter in signature.parameters.values()):
        return predicate(*positional, **values)
    return predicate(*positional, **arguments)


def _evaluate(contract: ContractLike, values: dict[str, object], *, comprehensive: bool) -> Evaluation:
    if contract.when is not None:
        gate = Contract(contract.when, contract.category, name=f"{contract.name or 'contract'} activation")
        try:
            decision = call_predicate(gate, values)
        except PredicateEvaluationError as exc:
            return Evaluation(contract, "error", detail="activation", error=exc)
        if not decision.ok:
            _cover(contract.identifier or contract.name, "inactive")
            return Evaluation(contract, "skip", detail="activation")
    if isinstance(contract, Contract):
        try:
            result = call_predicate(contract, values)
        except (PredicateEvaluationError, ContractDefinitionError) as exc:
            return Evaluation(contract, "error", error=exc)
        status = "pass" if result.ok else "fail"
        _cover(contract.identifier or contract.name, status)
        return Evaluation(contract, status, result.detail, result.expected, result.actual)
    children: list[Evaluation] = []
    if contract.operator == "not":
        child = _evaluate(_mapped(contract, contract.parts[0]), values, comprehensive=comprehensive)
        children.append(child)
        status = "error" if child.status == "error" else "skip" if child.status == "skip" else "fail" if child.status == "pass" else "pass"
        return Evaluation(contract, status, children=tuple(children))
    if contract.operator == "and":
        stopped = False
        for part in contract.parts:
            if stopped:
                children.append(_short_circuit(part))
                continue
            child = _evaluate(_mapped(contract, part), values, comprehensive=comprehensive)
            children.append(child)
            stopped = child.status in {"fail", "error"} and not comprehensive
        status = "error" if any(child.status == "error" for child in children) else "fail" if any(child.status == "fail" for child in children) else "pass"
        return Evaluation(contract, status, children=tuple(children))
    if contract.operator == "or":
        stopped = False
        for part in contract.parts:
            if stopped:
                children.append(_short_circuit(part))
                continue
            child = _evaluate(_mapped(contract, part), values, comprehensive=comprehensive)
            children.append(child)
            stopped = child.status == "pass" and not comprehensive
        status = "pass" if any(child.status == "pass" for child in children) else "error" if any(child.status == "error" for child in children) else "fail"
        return Evaluation(contract, status, children=tuple(children))
    if contract.operator == "xor":
        children.extend(_evaluate(_mapped(contract, part), values, comprehensive=True) for part in contract.parts)
        passed = [child for child in children if child.status == "pass"]
        status = "error" if any(child.status == "error" for child in children) else "pass" if len(passed) == 1 else "fail"
        return Evaluation(contract, status, children=tuple(children))
    first = _evaluate(_mapped(contract, contract.parts[0]), values, comprehensive=comprehensive)
    children.append(first)
    if first.status == "fail" and not comprehensive:
        children.append(_short_circuit(contract.parts[1]))
        return Evaluation(contract, "pass", children=tuple(children))
    second = _evaluate(_mapped(contract, contract.parts[1]), values, comprehensive=comprehensive)
    children.append(second)
    status = "error" if "error" in {first.status, second.status} else "pass" if second.status == "pass" else "fail"
    return Evaluation(contract, status, children=tuple(children))


def _short_circuit(part: ContractLike) -> Evaluation:
    _cover(part.identifier or part.name, "short-circuit")
    return Evaluation(part, "skip", detail="short-circuit")


def _mapped(parent: ContractLike, part: ContractLike) -> ContractLike:
    """Give a component the parent's argument mapping when it does not have one."""
    if part.argument or part.arguments or not (parent.argument or parent.arguments):
        return part
    return part.applied(argument=parent.argument or None, arguments=parent.arguments or None)


def _identity(func: Callable[..., object], contract: ContractLike) -> ContractLike:
    if contract.identifier:
        module = getattr(func, "__module__", "")
        key = (module, contract.identifier)
        previous = _BY_IDENTITY.get(key)
        qualname = getattr(func, "__qualname__", "")
        if previous is not None and previous != qualname:
            raise ContractDefinitionError(f"Duplicate contract identifier {contract.identifier!r} in {module}.")
        _BY_IDENTITY[key] = qualname
        return contract
    category = contract.category
    generated = f"{category}:{getattr(func, '__qualname__', func.__name__)}:{len(getattr(func, '__contractkit_contracts__', ())) + 1}"
    return contract.applied(identifier=generated)


def _validate_binding(func: Callable[..., object], contract: ContractLike) -> None:
    if isinstance(contract, Composite):
        for part in contract.parts:
            inherited = part
            if not part.argument and contract.argument:
                inherited = part.applied(argument=contract.argument)
            if not part.arguments and contract.arguments:
                inherited = inherited.applied(arguments=contract.arguments)
            _validate_binding(func, inherited)
        return
    for item in walk(contract):
        if not isinstance(item, Contract) or item.predicate is None:
            continue
        target = _signature(func)
        if target is None:
            raise ContractDefinitionError("Cannot inspect this predicate or callable.")
        signature = _signature(item.predicate)
        names = set(target.parameters)
        mapped = {left for left, _right in item.arguments}
        supplied = set(RESERVED)
        if item.category == "yield":
            supplied.add("value")
        if item.category == "receive":
            supplied.update({"value", "sent"})
        if signature is None:
            source = _single_argument(item)
            if source in supplied or source in names:
                continue
            raise ContractDefinitionError(f"Predicate parameter {source!r} does not match {getattr(func, '__qualname__', func)}.")
        for parameter in signature.parameters.values():
            if parameter.kind in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}:
                continue
            source = dict(item.arguments).get(parameter.name, parameter.name)
            if parameter.name in RESERVED and parameter.name in names and parameter.name not in mapped:
                raise ContractDefinitionError(f"{parameter.name!r} is both a callable argument and a contract context name. Map it explicitly.")
            if source in supplied or source in names or parameter.default is not inspect.Parameter.empty or item.argument:
                continue
            if parameter.name not in names:
                raise ContractDefinitionError(f"Predicate parameter {parameter.name!r} does not match {getattr(func, '__qualname__', func)}.")


def add_contract(func: Any, contract: ContractLike | None) -> Any:
    """Attach ``contract`` and return a wrapper. The original object is not mutated."""
    if isinstance(func, classmethod):
        return classmethod(add_contract(func.__func__, contract))
    if isinstance(func, staticmethod):
        return staticmethod(add_contract(func.__func__, contract))
    if isinstance(func, property):
        return property(
            add_contract(func.fget, contract) if func.fget is not None else None,
            add_contract(func.fset, contract) if func.fset is not None else None,
            add_contract(func.fdel, contract) if func.fdel is not None else None,
            doc=func.__doc__,
        )
    if isinstance(func, type):
        current_init = cast(Any, vars(func)).get("__init__", object.__init__)
        func.__init__ = add_contract(current_init, contract)  # type: ignore[misc]
        return func
    if not callable(func):
        raise ContractDefinitionError("Contracts can only be attached to callables, properties, or classes.")
    original = getattr(func, "__contractkit_original__", func)
    existing = list(getattr(func, "__contractkit_contracts__", ()))
    if contract is not None:
        _validate_binding(original, contract)
        existing.append(_identity(original, contract))
    wrapped = _build(original, tuple(existing))
    _remember(original, wrapped)
    _emit("contract-registered", identifier=existing[-1].identifier if existing else "", callable=getattr(original, "__qualname__", ""))
    return wrapped


def _remember(original: Callable[..., object], wrapped: Callable[..., object]) -> None:
    with _LOCK:
        try:
            _BY_CALLABLE[original] = tuple(getattr(wrapped, "__contractkit_contracts__", ()))
        except TypeError:
            return


def lookup_callable(func: Callable[..., object]) -> tuple[ContractLike, ...]:
    """Return the contracts registered for ``func``."""
    original = getattr(func, "__contractkit_original__", func)
    return _BY_CALLABLE.get(original, ())


def lookup_identifier(identifier: str) -> tuple[ContractLike, ...]:
    """Return live contracts with this identifier. Collected functions may already be gone."""
    found: list[ContractLike] = []
    for contracts in list(_BY_CALLABLE.values()):
        found.extend(contract for contract in contracts if contract.identifier == identifier)
    return tuple(found)


def lookup_module(module: str) -> tuple[tuple[str, tuple[ContractLike, ...]], ...]:
    """Return ``(qualname, contracts)`` for live callables defined in ``module``."""
    rows = []
    for func, contracts in list(_BY_CALLABLE.items()):
        if getattr(func, "__module__", "") == module:
            rows.append((getattr(func, "__qualname__", ""), contracts))
    return tuple(rows)


def lookup_class(cls: type) -> tuple[tuple[str, tuple[ContractLike, ...]], ...]:
    """Return contracts declared on ``cls`` itself."""
    rows = []
    for name, attribute in vars(cls).items():
        host = attribute.__func__ if isinstance(attribute, (classmethod, staticmethod)) else attribute
        contracts = getattr(host, "__contractkit_contracts__", ())
        if contracts:
            rows.append((name, tuple(contracts)))
    invariants = tuple(getattr(cls, "__contractkit_invariants__", ())) + tuple(getattr(cls, "__contractkit_class_invariants__", ()))
    if invariants:
        rows.append(("__invariants__", invariants))
    return tuple(rows)


def lookup_category(category: str) -> tuple[ContractLike, ...]:
    """Return live contracts in one category."""
    found: list[ContractLike] = []
    for contracts in list(_BY_CALLABLE.values()):
        found.extend(contract for contract in contracts if contract.category == category)
    return tuple(found)


def lookup_tag(tag: str) -> tuple[ContractLike, ...]:
    """Return live contracts that carry ``tag``."""
    found: list[ContractLike] = []
    for contracts in list(_BY_CALLABLE.values()):
        found.extend(contract for contract in contracts if tag in contract.tags)
    return tuple(found)


def unregister(func: Callable[..., object]) -> None:
    """Drop registry records for ``func``. Existing wrappers keep their behaviour."""
    original = getattr(func, "__contractkit_original__", func)
    contracts = _BY_CALLABLE.pop(original, ())
    module = getattr(original, "__module__", "")
    for contract in contracts:
        if contract.identifier and _BY_IDENTITY.get((module, contract.identifier)) == getattr(original, "__qualname__", ""):
            _BY_IDENTITY.pop((module, contract.identifier), None)


def unregister_extension(kind: str, name: str) -> None:
    """Remove one registered extension."""
    found = _EXTENSIONS.get(kind)
    if found is not None:
        found.pop(name, None)


def _build(original: Callable[..., object], contracts: tuple[ContractLike, ...]) -> Callable[..., object]:
    if inspect.isasyncgenfunction(original):

        @functools.wraps(original)
        def async_gen_wrapper(*args: object, **kwargs: object) -> Any:
            return _async_generator(original, contracts, args, kwargs)

        wrapper: Callable[..., object] = async_gen_wrapper
    elif inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def async_wrapper(*args: object, **kwargs: object) -> object:
            return await _run_async(original, contracts, args, kwargs)

        wrapper = async_wrapper
    elif inspect.isgeneratorfunction(original):

        @functools.wraps(original)
        def gen_wrapper(*args: object, **kwargs: object) -> Any:
            return _generator(original, contracts, args, kwargs)

        wrapper = gen_wrapper
    else:

        @functools.wraps(original)
        def sync_wrapper(*args: object, **kwargs: object) -> object:
            return _run_sync(original, contracts, args, kwargs)

        wrapper = sync_wrapper
    wrapper.__contractkit_wrapped__ = True  # type: ignore[attr-defined]
    wrapper.__contractkit_original__ = original  # type: ignore[attr-defined]
    wrapper.__contractkit_contracts__ = contracts  # type: ignore[attr-defined]
    with contextlib.suppress(TypeError, ValueError):
        wrapper.__signature__ = inspect.signature(original)  # type: ignore[attr-defined]
    if getattr(original, "__isabstractmethod__", False):
        wrapper.__isabstractmethod__ = True  # type: ignore[attr-defined]
    return wrapper


@dataclass
class _Call:
    original: Callable[..., object]
    contracts: tuple[ContractLike, ...]
    bound: inspect.BoundArguments
    old: OriginalState
    invocation_id: str
    profile: Profile
    instance: object
    owner: type | None
    context_token: Token[dict[str, str] | None] | None = None


def _prepare(original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> _Call | None:
    profile, _source = _select_profile(original)
    context = _push_context(original)
    try:
        _emit("invocation-started", callable=getattr(original, "__qualname__", ""))
        instance, owner = _subject(original, args)
        if _bypass(profile, contracts, owner):
            if profile.statistics:
                _bump("disabled")
            _CONTEXT.reset(context)
            return None
        signature = inspect.signature(original)
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        if instance is None:
            instance, owner = _subject_from_bound(original, bound)
        old = _capture(contracts, bound, profile)
        call = _Call(original, contracts, bound, old, uuid.uuid4().hex, profile, instance, owner)
        call.context_token = context
        return call
    except BaseException:
        _CONTEXT.reset(context)
        raise


def _bypass(profile: Profile, contracts: tuple[ContractLike, ...], owner: type | None) -> bool:
    if any(_enabled(profile, contract) for contract in contracts):
        return False
    if owner is None:
        return True
    applicable = _class_invariants(owner) + _class_level_invariants(owner)
    return not any(_enabled(profile, contract) for contract in applicable)


def _matches_original(attribute: object, original: Callable[..., object]) -> bool:
    seen: set[int] = set()
    current = attribute
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if current is original:
            return True
        function = getattr(current, "__func__", None)
        wrapped = getattr(current, "__contractkit_original__", None)
        nxt = function if function is not None and function is not current else wrapped
        if nxt is current:
            break
        current = nxt
    return False


def _subject(original: Callable[..., object], args: tuple[object, ...]) -> tuple[object, type | None]:
    if not args:
        return None, None
    candidate = args[0]
    kind = candidate if isinstance(candidate, type) else type(candidate)
    attribute = getattr(kind, getattr(original, "__name__", ""), None)
    if _matches_original(attribute, original):
        return candidate, kind
    return None, None


def _subject_from_bound(original: Callable[..., object], bound: inspect.BoundArguments) -> tuple[object, type | None]:
    values = list(bound.arguments.values())
    return _subject(original, tuple(values[:1]))


def _capture(contracts: tuple[ContractLike, ...], bound: inspect.BoundArguments, profile: Profile) -> OriginalState:
    state = OriginalState()
    if not profile.capture:
        return state
    values = _values(bound, state, None, None, {})
    for contract in contracts:
        if not isinstance(contract, Contract) or not dict(contract.metadata).get("capture"):
            continue
        if contract.predicate is None:
            raise CaptureError(f"Capture {contract.name!r} has no producer.")
        _emit("capture-started", name=contract.name)
        try:
            raw = _invoke_predicate(contract, values)
            stored = _snapshot(raw, contract.strategy if contract.strategy not in {"equality"} else "direct", dict(contract.metadata).get("copy"))
        except CaptureError:
            raise
        except Exception as exc:
            raise CaptureError(f"Capture {contract.name!r} failed.") from exc
        state._values[contract.name] = stored
        state._strategies[contract.name] = contract.strategy
        _emit("capture-completed", name=contract.name)
    return state


def _public_attrs(value: object) -> dict[str, object]:
    data = getattr(value, "__dict__", None)
    if not isinstance(data, dict):
        return {}
    return {key: item for key, item in data.items() if not str(key).startswith("_")}


def _freeze(value: object) -> object:
    try:
        return copy.deepcopy(value)
    except Exception:
        return value


def _snapshot(value: object, strategy: str, copy_fn: object) -> object:
    if strategy in {"direct", "reference", "equality"}:
        return _guard_capture(value)
    try:
        if strategy == "shallow":
            return _guard_capture(copy.copy(value))
        if strategy == "deep":
            return _guard_capture(copy.deepcopy(value))
        if strategy == "fingerprint":
            return _guard_capture(str(hash(repr(value))))
        if strategy == "custom" and callable(copy_fn):
            return _guard_capture(copy_fn(value))
        provider = extension("capture", strategy)
        if callable(provider):
            return _guard_capture(provider(value))
    except CaptureError:
        raise
    except Exception as exc:
        raise CaptureError(f"Snapshot strategy {strategy!r} failed.") from exc
    raise CaptureError(f"Unknown or incomplete snapshot strategy {strategy!r}.")


def _guard_capture(value: object) -> object:
    limit = active_profile().max_capture
    if limit and len(repr(value)) > limit:
        raise CaptureError(f"Captured value exceeds {limit} characters.")
    return value


def _values(bound: inspect.BoundArguments, old: OriginalState | None, result: object, exception: BaseException | None, context: dict[str, object], yielded: object = None) -> dict[str, object]:
    values: dict[str, object] = dict(bound.arguments)
    values.update(context)
    if old is not None:
        values["old"] = old
    if result is not None or "result" not in values:
        values["result"] = result
    if exception is not None:
        values["exception"] = exception
    if yielded is not None:
        values["yielded"] = yielded
        values["value"] = yielded
    return values


def _groups(call: _Call, category: str) -> list[list[ContractLike]]:
    own = [contract for contract in call.contracts if contract.category == category and _enabled(call.profile, contract)]
    inherited = [contract for contract in _inherited(call) if contract.category == category and _enabled(call.profile, contract)]
    if category != "precondition":
        return [inherited + own] if inherited or own else []
    strengthened = [contract for contract in own if contract.strengthen]
    ordinary = [contract for contract in own if not contract.strengthen]
    groups = []
    if inherited and not strengthened:
        groups.append(inherited)
    if ordinary:
        groups.append(ordinary)
    if strengthened:
        groups.append(inherited + strengthened)
    if not groups and own:
        groups.append(own)
    return [group for group in groups if group]


def _inherited(call: _Call) -> tuple[ContractLike, ...]:
    if call.owner is None:
        return ()
    found: list[ContractLike] = []
    seen: set[int] = set()
    name = getattr(call.original, "__name__", "")
    for base in call.owner.mro()[1:]:
        attribute = base.__dict__.get(name)
        if attribute is None:
            continue
        host = attribute.__func__ if isinstance(attribute, (classmethod, staticmethod)) else attribute
        contracts = getattr(host, "__contractkit_contracts__", ())
        for contract in contracts:
            if id(contract) in seen:
                continue
            seen.add(id(contract))
            found.append(contract)
    return tuple(found)


def _contracts_on(owner: type, attribute: str) -> tuple[ContractLike, ...]:
    found: list[ContractLike] = []
    seen: set[int] = set()
    for base in owner.mro():
        for contract in getattr(base, attribute, ()):
            if id(contract) in seen:
                continue
            seen.add(id(contract))
            found.append(contract)
    return tuple(found)


def _class_invariants(owner: type) -> tuple[ContractLike, ...]:
    return _contracts_on(owner, "__contractkit_invariants__")


def _class_level_invariants(owner: type) -> tuple[ContractLike, ...]:
    return _contracts_on(owner, "__contractkit_class_invariants__")


def _check_phase(call: _Call, category: str, values: dict[str, object]) -> None:
    groups = _groups(call, category)
    if category != "precondition":
        failures = []
        for group in groups:
            failures.extend(_failing(call, group, values))
        _raise_failures(call, category, failures, values)
        return
    if not groups:
        return
    failure_sets = []
    for group in groups:
        failing = _failing(call, group, values)
        if not failing:
            return
        failure_sets.append(failing)
    _raise_failures(call, category, failure_sets[-1] if failure_sets else [], values)


def _failing(call: _Call, contracts: list[ContractLike], values: dict[str, object]) -> list[Evaluation]:
    failures = []
    ordered = sorted(contracts, key=lambda contract: contract.priority)
    for contract in ordered:
        evaluation = _evaluate(contract, values, comprehensive=call.profile.comprehensive)
        if evaluation.status == "error" and evaluation.error is not None:
            raise evaluation.error
        if evaluation.status == "fail":
            failures.append(evaluation)
            if call.profile.handler == "raise" and not call.profile.comprehensive:
                break
    return failures


def _raise_failures(call: _Call, category: str, failures: list[Evaluation], values: dict[str, object]) -> None:
    if not failures:
        if call.profile.statistics:
            _bump("passed", category=category)
        return
    violations = tuple(_violation(call, category, evaluation, values) for evaluation in failures)
    raising = False
    for evaluation, violation in zip(failures, violations, strict=True):
        scoped = _profile_for_contract(call.profile, evaluation.contract)
        _dispatch(scoped, violation)
        if scoped.handler == "raise":
            raising = True
    if raising:
        kind = VIOLATION_TYPES.get(category, ContractViolation)
        if len(violations) == 1:
            raise kind(violations[0])
        raise AggregateViolation(violations[0], violations)


def _dispatch(profile: Profile, violation: Violation) -> None:
    current = _COLLECTED.get()
    if profile.max_violations and len(current) >= profile.max_violations:
        return
    _COLLECTED.set(current + (violation,))
    if profile.statistics:
        _bump("failed", contract=violation.identifier or violation.name, category=violation.category)
    _emit("contract-failed", identifier=violation.identifier)
    _emit("violation-generated", identifier=violation.identifier)
    if profile.handler == "warn":
        warnings.warn(violation.message, stacklevel=3)
    elif profile.handler == "log":
        logger.warning(violation.message)
    elif profile.handler == "callback" and profile.callback is not None:
        try:
            profile.callback(violation)
        except Exception as exc:
            raise ContractViolation(violation) from exc
    if profile.handler == "raise":
        return


def _violation(call: _Call, category: str, evaluation: Evaluation, values: dict[str, object]) -> Violation:
    contract = evaluation.contract
    message = contract.message or f"{category} failed: {contract.name or contract.identifier or predicate_source(getattr(contract, 'predicate', None))}"
    arguments = {key: _redact(call.profile, key, value) for key, value in call.bound.arguments.items()} if call.profile.diagnostics else {}
    result = None if not call.profile.diagnostics else _redact(call.profile, "result", values.get("result"))
    old = {key: _redact(call.profile, str(key), value) for key, value in call.old.as_dict().items()} if call.profile.diagnostics else {}
    return Violation(
        identifier=contract.identifier,
        name=contract.name,
        category=category,
        message=message,
        severity=contract.severity,
        error_code=contract.error_code,
        description=contract.description,
        source_file=contract.source_file,
        source_line=contract.source_line,
        callable_name=getattr(call.original, "__qualname__", ""),
        signature=str(call.bound.signature),
        phase=category,
        invocation_id=call.invocation_id,
        arguments=arguments,
        result=result,
        old=old,
        expected=None if not call.profile.diagnostics else _redact(call.profile, "expected", evaluation.expected),
        actual=None if not call.profile.diagnostics else _redact(call.profile, "actual", evaluation.actual),
        original_exception=exception if isinstance(exception := values.get("exception"), BaseException) else None,
        profile=call.profile.name,
        timestamp=datetime.now(UTC).isoformat(),
        metadata=dict(contract.metadata),
        evaluation=evaluation,
    )


def _redact(profile: Profile, name: str, value: object) -> object:
    """Hide a value by name, path, type, or predicate, then limit its representation."""
    if _redacted(profile, name, value):
        return "***"
    if isinstance(value, dict):
        return {key: _redact(profile, f"{name}.{key}" if name else str(key), item) for key, item in value.items()}
    text = repr(value)
    if len(text) > profile.max_repr:
        return text[: profile.max_repr] + "..."
    return value


def _redacted(profile: Profile, name: str, value: object) -> bool:
    if name in profile.redact_names or name in profile.redact_paths:
        return True
    if any(name == path or name.endswith("." + path) or path.endswith("." + name) for path in profile.redact_paths):
        return True
    if any(isinstance(value, kind) for kind in profile.redact_types):
        return True
    predicate = profile.redact_predicate
    return bool(predicate is not None and predicate(name, value))


def _run_sync(original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> object:
    prepared = _prepare(original, contracts, args, kwargs)
    if prepared is None:
        return original(*args, **kwargs)
    values = _values(prepared.bound, prepared.old, None, None, {})
    try:
        _enter_invariants(prepared)
        _check_phase(prepared, "precondition", values)
        _emit("contract-passed", phase="precondition")
        result = original(*prepared.bound.args, **prepared.bound.kwargs)
        _after_success(prepared, result)
        return result
    except ContractViolation:
        raise
    except Exception as exc:
        _after_error(prepared, exc)
        raise
    finally:
        _leave_invariants(prepared)
        _finish_context(prepared)


async def _run_async(original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> object:
    prepared = _prepare(original, contracts, args, kwargs)
    if prepared is None:
        return await original(*args, **kwargs)  # type: ignore[misc]
    values = _values(prepared.bound, prepared.old, None, None, {})
    try:
        _enter_invariants(prepared)
        _check_phase(prepared, "precondition", values)
        result = await original(*prepared.bound.args, **prepared.bound.kwargs)  # type: ignore[misc]
        _after_success(prepared, result)
        return result
    except ContractViolation:
        raise
    except Exception as exc:
        _after_error(prepared, exc)
        raise
    finally:
        _leave_invariants(prepared)
        _finish_context(prepared)


def _after_success(call: _Call, result: object) -> None:
    values = _values(call.bound, call.old, result, None, {})
    _check_phase(call, "postcondition", values)
    _check_state(call, values)
    _emit("invocation-completed", invocation=call.invocation_id)


def _after_error(call: _Call, exc: Exception) -> None:
    values = _values(call.bound, call.old, None, exc, {})
    exceptional = [contract for contract in call.contracts if contract.category == "exceptional-postcondition" and _enabled(call.profile, contract)]
    if exceptional:
        _raise_failures(call, "exceptional-postcondition", _failing(call, exceptional, values), values)
    declared = [contract for contract in call.contracts if contract.category == "exception" and _enabled(call.profile, contract)]
    if not declared:
        return
    if any(_exception_allowed(contract, exc, values) for contract in declared):
        return
    evaluation = Evaluation(declared[0], "fail", detail=type(exc).__name__)
    violation = _violation(call, "exception", evaluation, values)
    violation.original_exception = exc
    scoped = _profile_for_contract(call.profile, declared[0])
    _dispatch(scoped, violation)
    if scoped.handler == "raise":
        raise VIOLATION_TYPES["exception"](violation) from exc


def _exception_leaves(exc: BaseException) -> tuple[BaseException, ...]:
    if isinstance(exc, BaseExceptionGroup):
        leaves: list[BaseException] = []
        for item in exc.exceptions:
            leaves.extend(_exception_leaves(item))
        return tuple(leaves)
    return (exc,)


def _exception_allowed(contract: ContractLike, exc: Exception, values: dict[str, object]) -> bool:
    if isinstance(exc, BaseExceptionGroup):
        leaves = _exception_leaves(exc)
        if isinstance(contract, Contract) and contract.prohibited_types and any(isinstance(leaf, contract.prohibited_types) for leaf in leaves):
            return False
        if isinstance(contract, Contract) and contract.exception_types and all(isinstance(leaf, contract.exception_types) for leaf in leaves):
            return True
    if not isinstance(contract, Contract):
        evaluation = _evaluate(contract, values, comprehensive=False)
        return evaluation.status == "pass"
    if contract.prohibited_types and isinstance(exc, contract.prohibited_types):
        return False
    if contract.exception_types and not isinstance(exc, contract.exception_types):
        return False
    if contract.predicate is None:
        return bool(contract.exception_types)
    evaluation = _evaluate(contract, values, comprehensive=False)
    return evaluation.status == "pass"


def _enter_invariants(call: _Call) -> None:
    if call.instance is None or call.owner is None:
        return
    depths = dict(_ACTIVE.get())
    marker = id(call.instance)
    depths[marker] = depths.get(marker, 0) + 1
    _ACTIVE.set(tuple(depths.items()))
    if depths[marker] == 1 and getattr(call.original, "__name__", "") != "__init__":
        _check_invariants(call, "enter")


def _leave_invariants(call: _Call) -> None:
    if call.instance is None:
        return
    depths = dict(_ACTIVE.get())
    marker = id(call.instance)
    current = depths.get(marker, 0)
    if current > 1:
        depths[marker] = current - 1
        _ACTIVE.set(tuple(depths.items()))
        return
    depths.pop(marker, None)
    _ACTIVE.set(tuple(depths.items()))
    pending = sys.exc_info()[0]
    if pending is not None and issubclass(pending, InvariantViolation):
        return
    phase = "init" if getattr(call.original, "__name__", "") == "__init__" else "exit"
    if phase == "init" and pending is not None:
        return
    _check_invariants(call, phase)


def _check_invariants(call: _Call, phase: str) -> None:
    if call.owner is None or call.instance is None:
        return
    if not isinstance(call.instance, type):
        _check_invariant_list(call, _class_invariants(call.owner), {"self": call.instance, "cls": call.owner})
    _check_invariant_list(call, _class_level_invariants(call.owner), {"self": call.owner, "cls": call.owner})


def _check_invariant_list(call: _Call, contracts: tuple[ContractLike, ...], context: dict[str, object]) -> None:
    enabled = [contract for contract in contracts if _enabled(call.profile, contract)]
    if not enabled:
        return
    values = _values(call.bound, call.old, None, None, context)
    _raise_failures(call, "invariant", _failing(call, enabled, values), values)


def _check_state(call: _Call, values: dict[str, object]) -> None:
    contracts = [contract for contract in call.contracts if contract.category in {"modification", "state"} and _enabled(call.profile, contract)]
    for contract in contracts:
        if isinstance(contract, Contract) and dict(contract.metadata).get("capture"):
            continue
        if isinstance(contract, Contract):
            _check_paths(call, contract, values)


def _lookup(values: dict[str, object], path: str) -> object:
    """Read ``path``. Steps may be attributes, ``[0]``, ``["key"]``, or ``[*]``."""
    steps = _path_steps(path)
    if not steps or steps[0][0] != "attr":
        raise CaptureError(f"Cannot read state path {path!r}.")
    current = values[str(steps[0][1])]
    for kind, key in steps[1:]:
        current = _path_step(current, kind, key, path)
    return current


def _path_steps(path: str) -> list[tuple[str, object]]:
    steps: list[tuple[str, object]] = []
    token = ""

    def flush() -> None:
        nonlocal token
        if token == "*":
            steps.append(("wildcard", None))
        elif token:
            steps.append(("attr", token))
        token = ""

    index = 0
    while index < len(path):
        char = path[index]
        if char == ".":
            flush()
            index += 1
            continue
        if char == "[":
            flush()
            end = path.find("]", index)
            if end < 0:
                raise CaptureError(f"Cannot read state path {path!r}.")
            body = path[index + 1 : end].strip()
            if body == "*":
                steps.append(("wildcard", None))
            elif len(body) >= 2 and body[0] == body[-1] and body[0] in {"'", '"'}:
                steps.append(("item", body[1:-1]))
            else:
                try:
                    steps.append(("item", int(body)))
                except ValueError as exc:
                    raise CaptureError(f"Cannot read state path {path!r}.") from exc
            index = end + 1
            continue
        token += char
        index += 1
    flush()
    return steps


def _path_step(current: object, kind: str, key: object, path: str) -> object:
    if kind == "wildcard":
        raise CaptureError(f"Wildcard path {path!r} does not name one value.")
    if kind == "item":
        try:
            return current[key]  # type: ignore[index]
        except (KeyError, IndexError, TypeError) as exc:
            raise CaptureError(f"Cannot read state path {path!r}.") from exc
    if isinstance(current, dict) and key in current:
        return current[key]
    try:
        return getattr(current, str(key))
    except AttributeError as exc:
        raise CaptureError(f"Cannot read state path {path!r}.") from exc


def _expand_path(values: dict[str, object], path: str) -> dict[str, object]:
    """Expand one path, including ``[*]`` and a trailing ``.*``, into concrete paths."""
    if path in {"*", ""} or path.endswith(".*"):
        return {}
    if "[*]" not in path:
        return {path: _lookup(values, path)}
    parent, _, _rest = path.partition("[*]")
    collection = _lookup(values, parent)
    found: dict[str, object] = {}
    if isinstance(collection, dict):
        for key, item in collection.items():
            rendered = repr(key) if isinstance(key, str) else str(key)
            found[f"{parent}[{rendered}]"] = item
    elif isinstance(collection, (list, tuple)):
        for index, item in enumerate(collection):
            found[f"{parent}[{index}]"] = item
    return found


def _permitted(path: str, allowed: tuple[str, ...]) -> bool:
    for item in allowed:
        if item in {"*", path}:
            return True
        if item.endswith(".*") and path.startswith(item[:-1]):
            return True
        if "[*]" in item and path.startswith(item.partition("[*]")[0] + "["):
            return True
        if path.startswith(item + ".") or path.startswith(item + "["):
            return True
    return False


def _check_modifies(call: _Call, contract: Contract, values: dict[str, object]) -> None:
    """Fail when a monitored attribute outside the permitted paths changed."""
    monitored = call.old._values.get("__monitored__", {})
    if not isinstance(monitored, dict):
        return
    roots = {path.split(".", 1)[0] for path in contract.paths}
    for path, previous in monitored.items():
        if not isinstance(path, str) or path.split(".", 1)[0] not in roots or _permitted(path, contract.paths):
            continue
        try:
            current = _lookup(values, path)
        except Exception:
            current = None
        if previous != current and previous != _freeze(current):
            _state_violation(call, contract, values, path, previous, current)
    for root in roots:
        if root not in values:
            continue
        for key in _public_attrs(values[root]):
            path = f"{root}.{key}"
            if path in monitored or _permitted(path, contract.paths):
                continue
            _state_violation(call, contract, values, path, None, getattr(values[root], key, None))


def _state_violation(call: _Call, contract: Contract, values: dict[str, object], path: str, previous: object, current: object) -> None:
    evaluation = Evaluation(contract, "fail", expected=previous, actual=current)
    violation = _violation(call, contract.category, evaluation, values)
    violation.path = path
    violation.strategy = contract.strategy or "equality"
    scoped = _profile_for_contract(call.profile, contract)
    _dispatch(scoped, violation)
    if scoped.handler == "raise":
        raise VIOLATION_TYPES.get(contract.category, ContractViolation)(violation)


def _check_paths(call: _Call, contract: Contract, values: dict[str, object]) -> None:
    if contract.name == "modifies":
        _check_modifies(call, contract, values)
        return
    for path in contract.paths:
        try:
            current = _lookup(values, path)
        except Exception as exc:
            raise CaptureError(f"Cannot read state path {path!r}.") from exc
        ok = _compare_state(contract, call.old._values.get(path), current)
        if not ok:
            evaluation = Evaluation(contract, "fail", expected=call.old._values.get(path), actual=current)
            violation = _violation(call, contract.category, evaluation, values)
            violation.path = path
            violation.strategy = contract.strategy
            _dispatch(call.profile, violation)
            if call.profile.handler == "raise":
                raise VIOLATION_TYPES.get(contract.category, ContractViolation)(violation)


def _compare_state(contract: Contract, previous: object, current: object) -> bool:
    strategy = contract.strategy
    amount = dict(contract.metadata).get("amount")
    compare = dict(contract.metadata).get("compare")
    if contract.name in {"unchanged", "preserved"}:
        return previous == current
    if contract.name == "changed":
        return previous != current
    if strategy == "increased" or contract.name == "increased":
        return isinstance(previous, (int, float)) and isinstance(current, (int, float)) and current > previous
    if strategy == "decreased" or contract.name == "decreased":
        return isinstance(previous, (int, float)) and isinstance(current, (int, float)) and current < previous
    if contract.name == "increased_by":
        return isinstance(previous, (int, float)) and isinstance(current, (int, float)) and current == previous + amount  # type: ignore[operator]
    if contract.name == "decreased_by":
        return isinstance(previous, (int, float)) and isinstance(current, (int, float)) and current == previous - amount  # type: ignore[operator]
    if callable(compare):
        return bool(compare(previous, current))
    provider = extension("compare", strategy)
    if callable(provider):
        return bool(provider(previous, current))
    return previous == current


class _BoundGenerator:
    """Generator proxy. ``throw`` and ``close`` are forwarded to the inner generator."""

    def __init__(self, original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self._original = original
        self._contracts = contracts
        self._args = args
        self._kwargs = kwargs
        self._inner: Generator[object, Any, object] | None = None
        self._prepared: _Call | None = None
        self._started = False
        self._closed = False

    def __iter__(self) -> _BoundGenerator:
        return self

    def __next__(self) -> object:
        return self.send(None)

    def _boot(self) -> _Call | None:
        if self._prepared is not None or self._inner is not None:
            return self._prepared
        prepared = _prepare(self._original, self._contracts, self._args, self._kwargs)
        self._prepared = prepared
        if prepared is None:
            produced = self._original(*self._args, **self._kwargs)
            if not inspect.isgenerator(produced):
                raise ContractDefinitionError("yield contracts require a generator function")
            self._inner = cast(Generator[object, Any, object], produced)
            return None
        values = _values(prepared.bound, prepared.old, None, None, {})
        _check_phase(prepared, "precondition", values)
        produced = self._original(*prepared.bound.args, **prepared.bound.kwargs)
        if not inspect.isgenerator(produced):
            raise ContractDefinitionError("yield contracts require a generator function")
        self._inner = cast(Generator[object, Any, object], produced)
        return prepared

    def send(self, value: object) -> object:
        if self._closed:
            raise StopIteration
        prepared = self._boot()
        inner = self._inner
        assert inner is not None
        try:
            if not self._started:
                if value is not None:
                    raise TypeError("can't send non-None value to a just-started generator")
                item = next(inner)
                self._started = True
            else:
                if prepared is not None:
                    _check_receives(prepared, value)
                item = inner.send(value)
        except StopIteration as stop:
            if prepared is not None:
                _after_success(prepared, stop.value)
            _finish_context(prepared)
            raise
        except ContractViolation:
            raise
        except Exception as exc:
            if prepared is not None:
                _after_error(prepared, exc)
            raise
        if prepared is not None:
            _check_yields(prepared, item)
        return item

    def throw(self, typ: type[BaseException] | BaseException, val: object = None, tb: object = None) -> object:
        self._boot()
        inner = self._inner
        assert inner is not None
        target = cast(Any, inner)
        try:
            if tb is None and val is None:
                return target.throw(typ)
            if tb is None:
                return target.throw(typ, val)
            return target.throw(typ, val, tb)
        finally:
            _finish_context(self._prepared)

    def close(self) -> None:
        self._closed = True
        try:
            if self._inner is not None:
                self._inner.close()
        finally:
            _finish_context(self._prepared)


class _BoundAsyncGenerator:
    """Async generator proxy. ``athrow`` and ``aclose`` are forwarded."""

    def __init__(self, original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self._original = original
        self._contracts = contracts
        self._args = args
        self._kwargs = kwargs
        self._inner: Any = None
        self._prepared: _Call | None = None
        self._started = False

    def __aiter__(self) -> _BoundAsyncGenerator:
        return self

    async def __anext__(self) -> object:
        return await self.asend(None)

    def _boot(self) -> _Call | None:
        if self._prepared is not None or self._inner is not None:
            return self._prepared
        prepared = _prepare(self._original, self._contracts, self._args, self._kwargs)
        self._prepared = prepared
        if prepared is None:
            self._inner = self._original(*self._args, **self._kwargs)
            return None
        _check_phase(prepared, "precondition", _values(prepared.bound, prepared.old, None, None, {}))
        self._inner = self._original(*prepared.bound.args, **prepared.bound.kwargs)
        return prepared

    async def asend(self, value: object) -> object:
        prepared = self._boot()
        try:
            if not self._started:
                if value is not None:
                    raise TypeError("can't send non-None value to a just-started async generator")
                item = await self._inner.__anext__()
                self._started = True
            else:
                if prepared is not None:
                    _check_receives(prepared, value)
                item = await self._inner.asend(value)
        except StopAsyncIteration:
            if prepared is not None:
                _after_success(prepared, None)
            _finish_context(prepared)
            raise
        except ContractViolation:
            raise
        except Exception as exc:
            if prepared is not None:
                _after_error(prepared, exc)
            raise
        if prepared is not None:
            _check_yields(prepared, item)
        return item

    async def athrow(self, typ: type[BaseException] | BaseException, val: object = None, tb: object = None) -> object:
        self._boot()
        try:
            if tb is None and val is None:
                return await self._inner.athrow(typ)
            if tb is None:
                return await self._inner.athrow(typ, val)
            return await self._inner.athrow(typ, val, tb)
        finally:
            _finish_context(self._prepared)

    async def aclose(self) -> None:
        try:
            if self._inner is None:
                self._boot()
            if self._inner is not None:
                await self._inner.aclose()
        finally:
            _finish_context(self._prepared)


def _generator(original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> Iterator[object]:
    return _BoundGenerator(original, contracts, args, kwargs)


def _async_generator(original: Callable[..., object], contracts: tuple[ContractLike, ...], args: tuple[object, ...], kwargs: dict[str, object]) -> Any:
    return _BoundAsyncGenerator(original, contracts, args, kwargs)


def _check_receives(call: _Call, sent: object) -> None:
    """Reject a value sent into a started generator before the body receives it."""
    contracts = [contract for contract in call.contracts if contract.category == "receive" and _enabled(call.profile, contract)]
    if not contracts:
        return
    values = _values(call.bound, call.old, None, None, {})
    values["value"] = sent
    values["sent"] = sent
    _raise_failures(call, "receive", _failing(call, contracts, values), values)


def _check_yields(call: _Call, item: object) -> None:
    contracts = [contract for contract in call.contracts if contract.category == "yield" and _enabled(call.profile, contract)]
    if not contracts:
        return
    values = _values(call.bound, call.old, None, None, {}, yielded=item)
    _raise_failures(call, "yield", _failing(call, contracts, values), values)


def _contract_scope(contract: ContractLike) -> str:
    if isinstance(contract, Contract):
        return str(dict(contract.metadata).get("scope", "instance"))
    return "instance"


def _install_invariants(cls: type, contracts: tuple[ContractLike, ...]) -> None:
    instance_contracts = tuple(contract for contract in contracts if _contract_scope(contract) != "class")
    class_contracts = tuple(contract for contract in contracts if _contract_scope(contract) == "class")
    if instance_contracts:
        existing = tuple(getattr(cls, "__contractkit_invariants__", ()))
        cls.__contractkit_invariants__ = existing + instance_contracts  # type: ignore[attr-defined]
    if class_contracts:
        existing_class = tuple(getattr(cls, "__contractkit_class_invariants__", ()))
        cls.__contractkit_class_invariants__ = existing_class + class_contracts  # type: ignore[attr-defined]
    for name, attribute in list(vars(cls).items()):
        if name.startswith("__") and name != "__init__":
            continue
        if isinstance(attribute, (classmethod, staticmethod, property)) or callable(attribute):
            setattr(cls, name, add_contract(attribute, None))


def validate_invariants(instance: object) -> None:
    """Evaluate invariants now, outside a method call. A class checks class-level invariants."""
    owner = instance if isinstance(instance, type) else type(instance)
    profile = active_profile()
    signature = inspect.signature(lambda self: None)
    bound = signature.bind(instance)
    call = _Call(validate_invariants, (), bound, OriginalState(), uuid.uuid4().hex, profile, instance, owner)
    _check_invariants(call, "explicit")


def _safe_signature(func: Callable[..., object]) -> str:
    try:
        return str(inspect.signature(func))
    except (TypeError, ValueError):
        return ""


def inspect_contracts(func: Any) -> dict[str, object]:
    """Return declared and inherited contracts. Predicates are not evaluated."""
    original = getattr(func, "__contractkit_original__", func)
    contracts = tuple(getattr(func, "__contractkit_contracts__", ()))
    inherited: tuple[ContractLike, ...] = ()
    module = sys.modules.get(getattr(original, "__module__", ""))
    qualname = getattr(original, "__qualname__", "")
    if module is not None and "." in qualname:
        owner = getattr(module, qualname.rsplit(".", 1)[0], None)
        if isinstance(owner, type):
            signature = inspect.signature(lambda self: None)
            bound = signature.bind(None)
            call = _Call(original, contracts, bound, OriginalState(), "", active_profile(), None, owner)
            inherited = _inherited(call)
    descriptions = []
    for item in contracts:
        descriptions.append(item.description if isinstance(item, (Contract, Composite)) else "")
    return {
        "callable": getattr(original, "__qualname__", repr(original)),
        "signature": _safe_signature(original),
        "docstring": inspect.getdoc(original) or "",
        "declared": contracts,
        "inherited": inherited,
        "descriptions": descriptions,
        "source": [predicate_source(item.predicate) if isinstance(item, Contract) else item.operator for item in contracts],
    }


def attach(
    func: Callable[..., object],
    *,
    requires: ContractLike | None = None,
    ensures: ContractLike | None = None,
    raises: tuple[type[BaseException], ...] = (),
    invariant: ContractLike | None = None,
    collection: ContractCollection | None = None,
    contracts: tuple[ContractLike, ...] = (),
) -> Callable[..., object]:
    """Return a new callable. ``func`` itself is left unchanged.

    ``collection`` and ``contracts`` can carry captures, invariants, and any other category.
    """
    wrapped: Any = func
    if isinstance(wrapped, type) and invariant is not None:
        chosen = invariant.applied(category="invariant") if isinstance(invariant, (Contract, Composite)) else invariant
        _install_invariants(wrapped, (chosen,))
        invariant = None
    if collection is not None:
        for contract in collection.contracts:
            wrapped = add_contract(wrapped, contract)
    for contract in contracts:
        wrapped = add_contract(wrapped, contract)
    if requires is not None:
        wrapped = add_contract(wrapped, requires.applied(category="precondition") if isinstance(requires, (Contract, Composite)) else requires)
    if ensures is not None:
        wrapped = add_contract(wrapped, ensures.applied(category="postcondition") if isinstance(ensures, (Contract, Composite)) else ensures)
    if invariant is not None:
        wrapped = add_contract(wrapped, invariant.applied(category="invariant") if isinstance(invariant, (Contract, Composite)) else invariant)
    if raises:
        wrapped = add_contract(wrapped, Contract(None, "exception", name="raises", exception_types=raises))
    return wrapped


def resolve_predicate(name: str, /, *args: object, **kwargs: object) -> object:
    """Call a predicate provider registered with ``register_extension("predicate", name, provider)``."""
    provider = extension("predicate", name)
    if not callable(provider):
        raise ContractDefinitionError(f"No predicate provider is registered as {name!r}.")
    return provider(*args, **kwargs)


def detach(func: Any) -> Any:
    """Return the original callable when ``func`` is a ContractKit wrapper."""
    return getattr(func, "__contractkit_original__", func)


def require(predicate: object = None, **options: object) -> Any:
    return _decorator("precondition", predicate, options)


def ensure(predicate: object = None, **options: object) -> Any:
    return _decorator("postcondition", predicate, options)


def invariant(predicate: object = None, **options: object) -> Any:
    scope = str(options.pop("scope", "instance"))

    def decorate(target: Any) -> Any:
        contract = _as_contract(predicate, "invariant", dict(options))
        metadata = dict(contract.metadata)
        metadata["scope"] = scope
        contract = contract.applied(metadata=metadata)
        if isinstance(target, type):
            _install_invariants(target, (contract,))
            return target
        return add_contract(target, contract)

    return decorate


def capture(name: str, producer: Callable[..., object], strategy: str = "direct", *, copy: Callable[[object], object] | None = None, **options: object) -> Callable[[Any], Any]:
    metadata = {"capture": True, "copy": copy}
    contract = Contract(producer, "state", name=name, paths=(name,), strategy=strategy, metadata=tuple(metadata.items()), **options)  # type: ignore[arg-type]

    def decorate(func: Any) -> Any:
        return add_contract(func, contract)

    return decorate


def raises(*types: type[BaseException], when: Callable[..., object] | None = None, prohibited: tuple[type[BaseException], ...] = (), **options: object) -> Callable[[Any], Any]:
    contract = Contract(when, "exception", name="raises", exception_types=types, prohibited_types=prohibited, **options)  # type: ignore[arg-type]

    def decorate(func: Any) -> Any:
        return add_contract(func, contract)

    return decorate


def ensures_on_error(predicate: object = None, **options: object) -> Any:
    return _decorator("exceptional-postcondition", predicate, options)


def yields(predicate: object = None, **options: object) -> Any:
    return _decorator("yield", predicate, options)


def receives(predicate: object = None, **options: object) -> Any:
    """Check each value sent into a generator after it has started."""
    return _decorator("receive", predicate, options)


@contextmanager
def check(*contracts: ContractLike, **values: object) -> Iterator[dict[str, object]]:
    """Check preconditions before the block and postconditions after a normal exit.

    The block receives a dictionary. Put the block's result in ``result`` when a postcondition should see it.
    """
    outcome: dict[str, object] = {}
    _check_supplied([contract for contract in contracts if contract.category != "postcondition"], values)
    try:
        yield outcome
    except BaseException:
        raise
    else:
        supplied = dict(values)
        supplied.update(outcome)
        _check_supplied([contract for contract in contracts if contract.category == "postcondition"], supplied)


def _check_supplied(contracts: list[ContractLike], values: dict[str, object]) -> None:
    if not contracts:
        return
    profile = active_profile()
    enabled = [contract for contract in contracts if _enabled(profile, contract)]
    if not enabled:
        return
    parameters = [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY) for name in values]
    bound = inspect.Signature(parameters).bind(**values)
    call = _Call(_check_supplied, tuple(enabled), bound, OriginalState(_values=dict(values)), uuid.uuid4().hex, profile, None, None)
    for category in dict.fromkeys(contract.category for contract in enabled):
        selected = [contract for contract in enabled if contract.category == category]
        _raise_failures(call, category, _failing(call, selected, values), values)


def modifies(*paths: str, **options: object) -> Callable[[Any], Any]:
    contract = Contract(None, "modification", name="modifies", paths=paths, **options)  # type: ignore[arg-type]

    def decorate(func: Any) -> Any:
        return add_contract(func, contract)

    return decorate


def unchanged(*paths: str, **options: object) -> Callable[[Any], Any]:
    contract = Contract(None, "modification", name="unchanged", paths=paths, strategy="equality", **options)  # type: ignore[arg-type]

    def decorate(func: Any) -> Any:
        return add_contract(func, contract)

    return decorate


def _decorator(category: str, predicate: object, options: dict[str, object]) -> Any:
    def decorate(func: Any) -> Any:
        return add_contract(func, _as_contract(predicate, category, options))

    return decorate


def _as_contract(predicate: object, category: str, options: dict[str, object]) -> ContractLike:
    if isinstance(predicate, (Contract, Composite)):
        return predicate.applied(category=category, **options)
    if not callable(predicate):
        raise ContractDefinitionError("A contract predicate must be callable.")
    file = ""
    line = 0
    try:
        file = inspect.getsourcefile(predicate) or ""
        line = inspect.getsourcelines(predicate)[1]
    except (OSError, TypeError):
        file, line = "", 0
    metadata = options.pop("metadata", ())
    if isinstance(metadata, dict):
        metadata = tuple(metadata.items())
    return Contract(predicate, category, source_file=file, source_line=line, metadata=metadata, **options)  # type: ignore[arg-type]


# Public decorator names from the specification.
requires = require
ensures = ensure


def _patch_capture_order() -> None:
    """Named state paths are snapshotted beside ordinary captures."""
    global _capture
    original_capture = _capture

    def capture_all(contracts: tuple[ContractLike, ...], bound: inspect.BoundArguments, profile: Profile) -> OriginalState:
        state = original_capture(contracts, bound, profile)
        for contract in contracts:
            watched = {"unchanged", "preserved", "changed", "increased", "decreased", "increased_by", "decreased_by", "equivalent", "modifies"}
            if isinstance(contract, Contract) and contract.paths and contract.name in watched:
                values = dict(bound.arguments)
                for path in contract.paths:
                    if path.endswith(".*") or path == "*":
                        continue
                    try:
                        expanded = _expand_path(values, path)
                    except Exception:
                        continue
                    for concrete, item in expanded.items():
                        state._values[concrete] = item
                if contract.name == "modifies":
                    current = state._values.get("__monitored__", {})
                    monitored = dict(current) if isinstance(current, dict) else {}
                    indexed = {path.partition("[")[0] for path in contract.paths if "[" in path}
                    roots = {path.split(".", 1)[0].split("[", 1)[0] for path in contract.paths}
                    for root in roots:
                        target = values.get(root)
                        for key, item in _public_attrs(target).items():
                            full = f"{root}.{key}"
                            if full in indexed:
                                continue
                            monitored[full] = _freeze(item)
                    for path in contract.paths:
                        if "[" not in path:
                            continue
                        try:
                            expanded = _expand_path(values, path if "[*]" in path else path.partition("[")[0] + "[*]")
                        except Exception:
                            continue
                        for concrete, item in expanded.items():
                            monitored[concrete] = _freeze(item)
                    state._values["__monitored__"] = monitored
        return state

    _capture = capture_all  # type: ignore[assignment]


_patch_capture_order()
