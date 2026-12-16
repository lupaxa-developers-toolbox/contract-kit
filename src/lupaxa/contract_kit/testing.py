"""Test helpers for expected violations and isolated enforcement.

``expect_violation`` works as a context manager for pytest and unittest.
Hypothesis is optional. ContractKit does not invert arbitrary predicates into generators.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from lupaxa.contract_kit.engine import collected_violations, custom_profile, enforcement
from lupaxa.contract_kit.errors import ContractViolation


@contextmanager
def expect_violation(*, phase: str | None = None, contract: str | None = None, code: str | None = None) -> Iterator[list[object]]:
    """Fail the test unless the block raises a matching contract violation."""
    profile = custom_profile(handler="raise", coverage=True, statistics=True)
    found: list[object] = []
    try:
        with enforcement(profile):
            yield found
    except ContractViolation as exc:
        violation = exc.violation
        found.append(violation)
        if phase is not None and violation.category != phase:
            raise AssertionError(f"Expected phase {phase}, got {violation.category}") from exc
        if contract is not None and contract not in {violation.identifier, violation.name}:
            raise AssertionError(f"Expected contract {contract}, got {violation.identifier or violation.name}") from exc
        if code is not None and violation.error_code != code:
            raise AssertionError(f"Expected code {code}, got {violation.error_code}") from exc
        return
    raise AssertionError("Expected a contract violation.")


@contextmanager
def expect_success() -> Iterator[None]:
    """Fail the test when the block raises a contract violation."""
    try:
        yield
    except ContractViolation as exc:
        raise AssertionError(f"Unexpected {exc.violation.category} violation: {exc.violation.message}") from exc


def evaluation_count(identifier: str) -> int:
    """Return how many collected violations name this contract in the active context."""
    return sum(1 for violation in collected_violations() if violation.identifier == identifier or violation.name == identifier)
