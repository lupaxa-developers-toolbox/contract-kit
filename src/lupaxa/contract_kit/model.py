"""Contract objects, composition, violations, and original-state snapshots."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from lupaxa.contract_kit.errors import ContractDefinitionError

RESERVED = frozenset({"result", "old", "exception", "context", "yielded"})
CATEGORIES = frozenset(
    {
        "precondition",
        "postcondition",
        "invariant",
        "exception",
        "exceptional-postcondition",
        "yield",
        "receive",
        "state",
        "modification",
    }
)


@dataclass(frozen=True)
class PredicateResult:
    """Structured predicate outcome. ``ok`` is the Boolean result."""

    ok: bool
    expected: object = None
    actual: object = None
    detail: str = ""


@dataclass(frozen=True)
class Contract:
    """One reusable behavioural contract. Invocation state is not stored here."""

    predicate: Callable[..., object] | None
    category: str
    identifier: str = ""
    name: str = ""
    description: str = ""
    when: Callable[..., object] | None = None
    severity: str = "error"
    error_code: str = ""
    message: str = ""
    priority: int = 0
    tags: tuple[str, ...] = ()
    metadata: tuple[tuple[str, object], ...] = ()
    argument: str = ""
    arguments: tuple[tuple[str, str], ...] = ()
    mandatory: bool = False
    strengthen: bool = False
    exception_types: tuple[type[BaseException], ...] = ()
    prohibited_types: tuple[type[BaseException], ...] = ()
    paths: tuple[str, ...] = ()
    strategy: str = "equality"
    source_file: str = ""
    source_line: int = 0

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ContractDefinitionError(f"Unknown contract category {self.category!r}.")

    def meta(self) -> MappingProxyType[str, object]:
        return MappingProxyType(dict(self.metadata))

    def applied(self, **changes: object) -> Contract:
        """Return a copy. The original reusable contract is left unchanged."""
        clean = {key: value for key, value in changes.items() if value is not None}
        if "metadata" in clean and isinstance(clean["metadata"], dict):
            clean["metadata"] = tuple(clean["metadata"].items())
        if "arguments" in clean and isinstance(clean["arguments"], dict):
            clean["arguments"] = tuple(clean["arguments"].items())
        updated = replace(self, **clean)  # type: ignore[arg-type]
        return updated

    def __and__(self, other: Contract | Composite) -> Composite:
        return Composite("and", (self, other))

    def __or__(self, other: Contract | Composite) -> Composite:
        return Composite("or", (self, other))

    def __xor__(self, other: Contract | Composite) -> Composite:
        return Composite("xor", (self, other))

    def __invert__(self) -> Composite:
        return Composite("not", (self,))

    def implies(self, other: Contract | Composite) -> Composite:
        """Logical implication. ``self`` false skips ``other``."""
        return Composite("implies", (self, other))


@dataclass(frozen=True)
class Composite:
    """A nested logical combination of contracts. Evaluation order is left to right."""

    operator: str
    parts: tuple[Contract | Composite, ...]
    identifier: str = ""
    name: str = ""
    description: str = ""
    when: Callable[..., object] | None = None
    severity: str = "error"
    error_code: str = ""
    message: str = ""
    priority: int = 0
    tags: tuple[str, ...] = ()
    metadata: tuple[tuple[str, object], ...] = ()
    argument: str = ""
    arguments: tuple[tuple[str, str], ...] = ()
    mandatory: bool = False
    strengthen: bool = False
    category: str = "precondition"
    exception_types: tuple[type[BaseException], ...] = ()
    prohibited_types: tuple[type[BaseException], ...] = ()
    paths: tuple[str, ...] = ()
    strategy: str = "equality"
    source_file: str = ""
    source_line: int = 0

    def __post_init__(self) -> None:
        if self.operator not in {"and", "or", "xor", "not", "implies"}:
            raise ContractDefinitionError(f"Unknown composition operator {self.operator!r}.")
        if self.operator == "not" and len(self.parts) != 1:
            raise ContractDefinitionError("NOT composition takes one contract.")
        if self.operator != "not" and len(self.parts) < 2:
            raise ContractDefinitionError(f"{self.operator} composition takes at least two contracts.")

    def meta(self) -> MappingProxyType[str, object]:
        return MappingProxyType(dict(self.metadata))

    def applied(self, **changes: object) -> Composite:
        clean = {key: value for key, value in changes.items() if value is not None}
        if "metadata" in clean and isinstance(clean["metadata"], dict):
            clean["metadata"] = tuple(clean["metadata"].items())
        if "arguments" in clean and isinstance(clean["arguments"], dict):
            clean["arguments"] = tuple(clean["arguments"].items())
        return replace(self, **clean)  # type: ignore[arg-type]

    def __and__(self, other: Contract | Composite) -> Composite:
        return Composite("and", (self, other), category=self.category)

    def __or__(self, other: Contract | Composite) -> Composite:
        return Composite("or", (self, other), category=self.category)

    def __xor__(self, other: Contract | Composite) -> Composite:
        return Composite("xor", (self, other), category=self.category)

    def __invert__(self) -> Composite:
        return Composite("not", (self,), category=self.category)

    def implies(self, other: Contract | Composite) -> Composite:
        return Composite("implies", (self, other), category=self.category)


ContractLike = Contract | Composite


@dataclass
class OriginalState:
    """Read-only captured values for one invocation. Attribute assignment fails."""

    _values: dict[str, object] = field(default_factory=dict)
    _strategies: dict[str, str] = field(default_factory=dict)

    def __getattr__(self, name: str) -> object:
        try:
            return self._values[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name: str, value: object) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        raise AttributeError("Captured original state cannot be modified by a predicate.")

    def as_dict(self) -> dict[str, object]:
        return dict(self._values)


@dataclass
class Evaluation:
    """One predicate outcome, including components skipped by short-circuit."""

    contract: ContractLike
    status: str
    detail: str = ""
    expected: object = None
    actual: object = None
    children: tuple[Evaluation, ...] = ()
    error: BaseException | None = None


@dataclass
class Violation:
    """Structured description of a failed contract. Fields are omitted when unknown."""

    identifier: str
    name: str
    category: str
    message: str
    severity: str = "error"
    error_code: str = ""
    description: str = ""
    source_file: str = ""
    source_line: int = 0
    callable_name: str = ""
    signature: str = ""
    phase: str = ""
    invocation_id: str = ""
    arguments: dict[str, object] = field(default_factory=dict)
    result: object = None
    old: dict[str, object] = field(default_factory=dict)
    current: dict[str, object] = field(default_factory=dict)
    expected: object = None
    actual: object = None
    original_exception: BaseException | None = None
    inheritance_path: tuple[str, ...] = ()
    profile: str = ""
    timestamp: str = ""
    duration_seconds: float = 0.0
    metadata: dict[str, object] = field(default_factory=dict)
    evaluation: Evaluation | None = None
    path: str = ""
    strategy: str = ""


@dataclass
class ContractCollection:
    """A named, versioned group of reusable contracts."""

    name: str
    contracts: tuple[ContractLike, ...] = ()
    namespace: str = ""
    version: str = ""
    metadata: tuple[tuple[str, object], ...] = ()

    def with_contract(self, contract: ContractLike) -> ContractCollection:
        return ContractCollection(self.name, self.contracts + (contract,), self.namespace, self.version, self.metadata)


_COLLECTIONS: dict[str, ContractCollection] = {}


def collection_key(collection: ContractCollection) -> str:
    """Return the registry key. A namespace prefixes the collection name."""
    return f"{collection.namespace}:{collection.name}" if collection.namespace else collection.name


def register_collection(collection: ContractCollection) -> None:
    """Register a collection for lookup. The definition is not executed again."""
    _COLLECTIONS[collection_key(collection)] = collection


def get_collection(name: str) -> ContractCollection:
    """Return a registered collection. The name may include a ``namespace:name`` key."""
    try:
        return _COLLECTIONS[name]
    except KeyError:
        raise KeyError(name) from None


def registered_collections() -> tuple[ContractCollection, ...]:
    """Return the registered collections in key order."""
    return tuple(_COLLECTIONS[key] for key in sorted(_COLLECTIONS))


def export_collection(collection: ContractCollection) -> dict[str, object]:
    """Export a declarative description. Predicate bodies are source text, not code."""
    contracts: list[dict[str, object]] = []
    for contract in collection.contracts:
        if isinstance(contract, Contract):
            contracts.append(
                {
                    "kind": "contract",
                    "category": contract.category,
                    "identifier": contract.identifier,
                    "name": contract.name,
                    "description": contract.description,
                    "predicate": predicate_source(contract.predicate),
                    "executable": False,
                }
            )
        else:
            contracts.append({"kind": "composite", "operator": contract.operator, "category": contract.category, "name": contract.name, "executable": False})
    return {
        "format_version": "1",
        "name": collection.name,
        "namespace": collection.namespace,
        "version": collection.version,
        "metadata": dict(collection.metadata),
        "contracts": contracts,
    }


def load_collection(payload: dict[str, object] | str) -> ContractCollection:
    """Load a collection from exported data. Embedded predicate text is never executed."""
    import json

    data = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(data, dict) or data.get("format_version") != "1":
        raise ValueError("Incompatible contract collection.")
    contracts: list[ContractLike] = []
    raw = data.get("contracts", [])
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            category = str(item.get("category") or "precondition")
            predicate_text = str(item.get("predicate") or "")
            contracts.append(
                Contract(
                    None,
                    category,
                    identifier=str(item.get("identifier") or ""),
                    name=str(item.get("name") or ""),
                    description=str(item.get("description") or ""),
                    metadata=(("unresolved", True), ("predicate", predicate_text)),
                )
            )
    metadata = data.get("metadata", {})
    pairs = tuple(metadata.items()) if isinstance(metadata, dict) else ()
    return ContractCollection(str(data.get("name") or ""), tuple(contracts), str(data.get("namespace") or ""), str(data.get("version") or ""), pairs)


def predicate_source(predicate: Callable[..., object] | None) -> str:
    """Return source text when Python can recover it, otherwise an unresolved marker."""
    if predicate is None:
        return "<unresolved>"
    try:
        return inspect.getsource(predicate).strip()
    except (OSError, TypeError):
        return "<unresolved>"


def walk(contract: ContractLike) -> tuple[ContractLike, ...]:
    """Return ``contract`` and every nested component, parent before children."""
    if isinstance(contract, Contract):
        return (contract,)
    nested: list[ContractLike] = [contract]
    for part in contract.parts:
        nested.extend(walk(part))
    return tuple(nested)
