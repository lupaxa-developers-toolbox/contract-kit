"""Exception hierarchy for contract definition, evaluation, and reporting."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lupaxa.contract_kit.model import Violation


class ContractKitError(Exception):
    """Base error. ``code`` is stable for machine-readable reporting."""

    code = "contractkit"


class ContractDefinitionError(ContractKitError):
    """The contract itself is invalid: binding, identity, or callable shape."""

    code = "definition"


class ConfigurationError(ContractKitError):
    """Configuration is missing, unknown, or contradicts another setting."""

    code = "configuration"


class InheritanceError(ContractKitError):
    """Contract inheritance could not be resolved."""

    code = "inheritance"


class CaptureError(ContractKitError):
    """A requested snapshot could not be taken. No substitute snapshot is used."""

    code = "capture"


class PredicateEvaluationError(ContractKitError):
    """The predicate raised. This is not a contract failure."""

    code = "predicate"


class ContractViolation(ContractKitError):
    """A contract was evaluated and did not hold."""

    code = "violation"

    def __init__(self, violation: Violation) -> None:
        super().__init__(violation.message or violation.category)
        self.violation = violation


class AggregateViolation(ContractViolation):
    """Several violations from one evaluation phase."""

    code = "aggregate"

    def __init__(self, violation: Violation, violations: tuple[Violation, ...]) -> None:
        super().__init__(violation)
        self.violations = violations


class PreconditionViolation(ContractViolation):
    code = "precondition"


class PostconditionViolation(ContractViolation):
    code = "postcondition"


class InvariantViolation(ContractViolation):
    code = "invariant"


class ExceptionContractViolation(ContractViolation):
    code = "exception"


class ExceptionalPostconditionViolation(ContractViolation):
    code = "exceptional-postcondition"


class YieldViolation(ContractViolation):
    code = "yield"


class ReceiveViolation(ContractViolation):
    code = "receive"


class StateModificationViolation(ContractViolation):
    code = "modification"


VIOLATION_TYPES: dict[str, type[ContractViolation]] = {
    "precondition": PreconditionViolation,
    "postcondition": PostconditionViolation,
    "invariant": InvariantViolation,
    "exception": ExceptionContractViolation,
    "exceptional-postcondition": ExceptionalPostconditionViolation,
    "yield": YieldViolation,
    "receive": ReceiveViolation,
    "modification": StateModificationViolation,
}
