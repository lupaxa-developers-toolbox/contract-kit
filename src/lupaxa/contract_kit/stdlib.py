"""Reusable predicates and contract factories.

Numerical contracts reject ``bool`` (it is a subclass of ``int``). ``NaN`` fails
every numerical comparison, including equality with itself. Infinities compare
by sign. Collection contracts refuse to exhaust a one-shot iterator unless
``materialise=True`` is passed. That choice is visible in the contract metadata.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence, Set

from lupaxa.contract_kit.errors import ContractDefinitionError
from lupaxa.contract_kit.model import Contract, PredicateResult

_NUMBERS = (int, float)


def _number(value: object) -> bool:
    return isinstance(value, _NUMBERS) and not isinstance(value, bool)


def _finite_number(value: object) -> bool:
    return _number(value) and math.isfinite(value)  # type: ignore[arg-type]


def _concrete(value: object, *, materialise: bool) -> object:
    if isinstance(value, (str, bytes, list, tuple, set, frozenset, dict)):
        return value
    if isinstance(value, (Sequence, Set, Mapping)) and not isinstance(value, (str, bytes)):
        return value
    if materialise and isinstance(value, Iterable):
        return list(value)
    raise ContractDefinitionError("Refusing to exhaust an iterator. Pass a concrete collection or materialise=True.")


def _contract(predicate: Callable[..., object], name: str, **options: object) -> Contract:
    category = str(options.pop("category", "precondition"))
    metadata = options.pop("metadata", ())
    if isinstance(metadata, dict):
        metadata = tuple(metadata.items())
    return Contract(predicate, category, name=name, metadata=metadata, **options)  # type: ignore[arg-type]


def is_none(**options: object) -> Contract:
    return _contract(lambda value: value is None, "is_none", **options)


def not_none(**options: object) -> Contract:
    return _contract(lambda value: value is not None, "not_none", **options)


def equal_to(expected: object, **options: object) -> Contract:
    return _contract(lambda value: value == expected, "equal_to", metadata={"expected": expected}, **options)


def not_equal_to(expected: object, **options: object) -> Contract:
    return _contract(lambda value: value != expected, "not_equal_to", **options)


def identical_to(expected: object, **options: object) -> Contract:
    return _contract(lambda value: value is expected, "identical_to", **options)


def instance_of(kind: type | tuple[type, ...], **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, kind), "instance_of", **options)


def subclass_of(kind: type, **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, type) and issubclass(value, kind), "subclass_of", **options)


def one_of(*choices: object, **options: object) -> Contract:
    allowed = set(choices)
    return _contract(lambda value: value in allowed, "one_of", **options)


def not_one_of(*choices: object, **options: object) -> Contract:
    banned = set(choices)
    return _contract(lambda value: value not in banned, "not_one_of", **options)


def truthy(**options: object) -> Contract:
    return _contract(lambda value: bool(value), "truthy", **options)


def falsy(**options: object) -> Contract:
    return _contract(lambda value: not bool(value), "falsy", **options)


def positive(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value > 0, "positive", **options)  # type: ignore[operator]


def negative(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value < 0, "negative", **options)  # type: ignore[operator]


def non_negative(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value >= 0, "non_negative", **options)  # type: ignore[operator]


def non_positive(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value <= 0, "non_positive", **options)  # type: ignore[operator]


def zero(**options: object) -> Contract:
    return _contract(lambda value: _number(value) and value == 0, "zero", **options)


def non_zero(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value != 0, "non_zero", **options)


def integer(**options: object) -> Contract:
    return _contract(lambda value: isinstance(value, int) and not isinstance(value, bool), "integer", **options)


def finite(**options: object) -> Contract:
    return _contract(lambda value: _finite_number(value), "finite", **options)


def between(low: float, high: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and low <= value <= high, "between", metadata={"low": low, "high": high}, **options)  # type: ignore[operator]


def greater_than(bound: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value > bound, "greater_than", **options)  # type: ignore[operator]


def less_than(bound: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value < bound, "less_than", **options)  # type: ignore[operator]


def greater_or_equal(bound: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value >= bound, "greater_or_equal", **options)  # type: ignore[operator]


def less_or_equal(bound: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and value <= bound, "less_or_equal", **options)  # type: ignore[operator]


def multiple_of(factor: float, **options: object) -> Contract:
    return _contract(lambda value: _finite_number(value) and factor != 0 and value % factor == 0, "multiple_of", **options)  # type: ignore[operator]


def divisible_by(factor: float, **options: object) -> Contract:
    return multiple_of(factor, **options).applied(name="divisible_by")


def approximately_equal(expected: float, *, rel_tol: float = 1e-9, abs_tol: float = 0.0, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        if not _number(value) or isinstance(expected, bool):
            return False
        if isinstance(value, float) and math.isnan(value) or isinstance(expected, float) and math.isnan(expected):
            return False
        if math.isinf(value) or math.isinf(expected):  # type: ignore[arg-type]
            return math.isinf(value) and math.isinf(expected) and math.copysign(1.0, value) == math.copysign(1.0, expected)  # type: ignore[arg-type]
        return math.isclose(value, expected, rel_tol=rel_tol, abs_tol=abs_tol)  # type: ignore[arg-type]

    return _contract(predicate, "approximately_equal", **options)


def empty(*, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: len(_concrete(value, materialise=materialise)) == 0, "empty", metadata={"materialise": materialise}, **options)  # type: ignore[arg-type]


def non_empty(*, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: len(_concrete(value, materialise=materialise)) > 0, "non_empty", metadata={"materialise": materialise}, **options)  # type: ignore[arg-type]


def length(size: int, *, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: len(_concrete(value, materialise=materialise)) == size, "length", metadata={"materialise": materialise}, **options)  # type: ignore[arg-type]


def minimum_length(size: int, *, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: len(_concrete(value, materialise=materialise)) >= size, "minimum_length", metadata={"materialise": materialise}, **options)  # type: ignore[arg-type]


def maximum_length(size: int, *, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: len(_concrete(value, materialise=materialise)) <= size, "maximum_length", metadata={"materialise": materialise}, **options)  # type: ignore[arg-type]


def unique(*, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        concrete = _concrete(value, materialise=materialise)
        if isinstance(concrete, (str, bytes, dict)):
            return True
        return len(list(concrete)) == len(set(concrete))  # type: ignore[call-overload]

    return _contract(predicate, "unique", metadata={"materialise": materialise}, **options)


_builtin_sorted = __import__("builtins").sorted


def sorted_values(reverse: bool = False, *, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        concrete = list(_concrete(value, materialise=materialise))  # type: ignore[arg-type]
        return concrete == _builtin_sorted(concrete, reverse=reverse)

    return _contract(predicate, "reverse_sorted" if reverse else "sorted", metadata={"materialise": materialise}, **options)


def sorted(**options: object) -> Contract:  # noqa: A001
    """Order contract. The Python builtin remains available as ``_builtin_sorted``."""
    return sorted_values(False, **options)


def reverse_sorted(*, materialise: bool = False, **options: object) -> Contract:
    return sorted_values(True, materialise=materialise, **options)


def _contains_value(value: object, item: object, *, materialise: bool) -> bool:
    concrete = _concrete(value, materialise=materialise)
    return item in concrete  # type: ignore[operator]


def contains(item: object, *, materialise: bool = False, **options: object) -> Contract:
    return _contract(lambda value: _contains_value(value, item, materialise=materialise), "contains", metadata={"materialise": materialise}, **options)


def contains_all(items: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    required = tuple(items)
    return _contract(lambda value: all(_contains_value(value, item, materialise=materialise) for item in required), "contains_all", **options)


def contains_any(items: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    required = tuple(items)
    return _contract(lambda value: any(_contains_value(value, item, materialise=materialise) for item in required), "contains_any", **options)


def subset_of(other: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    universe = set(other)
    return _contract(lambda value: set(_concrete(value, materialise=materialise)) <= universe, "subset_of", **options)  # type: ignore[arg-type]


def superset_of(other: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    needed = set(other)
    return _contract(lambda value: set(_concrete(value, materialise=materialise)) >= needed, "superset_of", **options)  # type: ignore[arg-type]


def disjoint_from(other: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    banned = set(other)
    return _contract(lambda value: set(_concrete(value, materialise=materialise)).isdisjoint(banned), "disjoint_from", **options)  # type: ignore[arg-type]


def permutation_of(other: Iterable[object], *, materialise: bool = False, **options: object) -> Contract:
    expected = _builtin_sorted(other, key=repr)
    return _contract(lambda value: _builtin_sorted(_concrete(value, materialise=materialise), key=repr) == expected, "permutation_of", **options)  # type: ignore[arg-type]


def all_items(item_contract: Contract, *, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        from lupaxa.contract_kit.engine import call_predicate

        return all(call_predicate(item_contract, {"value": item}).ok for item in _concrete(value, materialise=materialise))  # type: ignore[union-attr]

    return _contract(predicate, "all_items", metadata={"materialise": materialise}, **options)


def any_item(item_contract: Contract, *, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        from lupaxa.contract_kit.engine import call_predicate

        return any(call_predicate(item_contract, {"value": item}).ok for item in _concrete(value, materialise=materialise))  # type: ignore[union-attr]

    return _contract(predicate, "any_item", **options)


def no_items(item_contract: Contract, *, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        from lupaxa.contract_kit.engine import call_predicate

        return all(not call_predicate(item_contract, {"value": item}).ok for item in _concrete(value, materialise=materialise))  # type: ignore[union-attr]

    return _contract(predicate, "no_items", **options)


def exactly_n_items(item_contract: Contract, count: int, *, materialise: bool = False, **options: object) -> Contract:
    def predicate(value: object) -> bool:
        from lupaxa.contract_kit.engine import call_predicate

        matched = sum(1 for item in _concrete(value, materialise=materialise) if call_predicate(item_contract, {"value": item}).ok)  # type: ignore[union-attr]
        return matched == count

    return _contract(predicate, "exactly_n_items", **options)


def required_keys(*keys: object, **options: object) -> Contract:
    needed = set(keys)
    return _contract(lambda value: isinstance(value, Mapping) and needed <= set(value), "required_keys", category="precondition", **options)


def prohibited_keys(*keys: object, **options: object) -> Contract:
    banned = set(keys)
    return _contract(lambda value: isinstance(value, Mapping) and banned.isdisjoint(value), "prohibited_keys", **options)


def permitted_keys(*keys: object, **options: object) -> Contract:
    allowed = set(keys)
    return _contract(lambda value: isinstance(value, Mapping) and set(value) <= allowed, "permitted_keys", **options)


def key_matches(predicate: Callable[[object], object], **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, Mapping) and all(bool(predicate(key)) for key in value), "key_matches", **options)


def value_matches(predicate: Callable[[object], object], **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, Mapping) and all(bool(predicate(item)) for item in value.values()), "value_matches", **options)


def items_match(predicate: Callable[[object, object], object], **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, Mapping) and all(bool(predicate(key, item)) for key, item in value.items()), "items_match", **options)


def unchanged(path: str, **options: object) -> Contract:
    return Contract(None, "modification", name="unchanged", paths=(path,), strategy="equality", message=f"{path} must stay unchanged", **_plain(options))


def changed(path: str, **options: object) -> Contract:
    return Contract(None, "state", name="changed", paths=(path,), strategy="equality", **_plain(options))


def increased(path: str, **options: object) -> Contract:
    return Contract(None, "state", name="increased", paths=(path,), strategy="increased", **_plain(options))


def decreased(path: str, **options: object) -> Contract:
    return Contract(None, "state", name="decreased", paths=(path,), strategy="decreased", **_plain(options))


def increased_by(path: str, amount: float, **options: object) -> Contract:
    return Contract(None, "state", name="increased_by", paths=(path,), strategy="increased_by", metadata=(("amount", amount),), **_plain(options))


def decreased_by(path: str, amount: float, **options: object) -> Contract:
    return Contract(None, "state", name="decreased_by", paths=(path,), strategy="decreased_by", metadata=(("amount", amount),), **_plain(options))


def monotonic(path: str, *, direction: str = "non-decreasing", **options: object) -> Contract:
    return Contract(None, "state", name="monotonic", paths=(path,), strategy=direction, **_plain(options))


def preserved(path: str, **options: object) -> Contract:
    return unchanged(path, **options).applied(name="preserved")


def equivalent(path: str, *, compare: Callable[[object, object], bool] | None = None, **options: object) -> Contract:
    metadata: tuple[tuple[str, object], ...] = ()
    if compare is not None:
        metadata = (("compare", compare),)
    return Contract(None, "state", name="equivalent", paths=(path,), strategy="custom", metadata=metadata, **_plain(options))


def min_length(size: int, **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, str) and len(value) >= size, "min_length", **options)


def max_length(size: int, **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, str) and len(value) <= size, "max_length", **options)


def prefix(text: str, **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, str) and value.startswith(text), "prefix", **options)


def suffix(text: str, **options: object) -> Contract:
    return _contract(lambda value: isinstance(value, str) and value.endswith(text), "suffix", **options)


def matches(pattern: str, **options: object) -> Contract:
    compiled = re.compile(pattern)
    return _contract(lambda value: isinstance(value, str) and compiled.fullmatch(value) is not None, "matches", **options)


def charset(allowed: str, **options: object) -> Contract:
    permitted = set(allowed)
    return _contract(lambda value: isinstance(value, str) and set(value) <= permitted, "charset", **options)


def normalised(form: str = "NFC", **options: object) -> Contract:
    import unicodedata

    return _contract(lambda value: isinstance(value, str) and unicodedata.normalize(form, value) == value, "normalised", **options)


def _plain(options: dict[str, object]) -> dict[str, object]:
    clean = dict(options)
    metadata = clean.pop("metadata", None)
    if isinstance(metadata, dict):
        clean["metadata"] = tuple(metadata.items())
    return clean


def predicate_result(ok: bool, *, expected: object = None, actual: object = None, detail: str = "") -> PredicateResult:
    """Build a structured predicate result. Arbitrary objects are not treated as true."""
    return PredicateResult(ok, expected, actual, detail)
