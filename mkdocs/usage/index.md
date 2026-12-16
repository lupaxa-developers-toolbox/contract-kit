<div class="lupaxa-page-card" markdown>

# Usage

Attach a contract with a decorator, with `attach`, with `check` around a block, or by constructing a `Contract` and reusing it. Several contracts may sit on one callable. Within one function, preconditions are all required.
Across an override, a caller that satisfied
the parent precondition can still call the child.

## Typical Workflow

1. Declare the obligation or the guarantee.
2. Choose a profile. `full` raises. `monitor` records and continues.
3. Inspect violations, coverage, or a manifest when you need a report.

```bash
contractkit scan ./src
contractkit validate ./src
```

## Preconditions and Postconditions

The predicate parameter names match the callable arguments. `result`, `old`, `exception`, `context`, and `yielded` are reserved for the engine. If the callable already uses one of those names, map it explicitly. A silent choice is not made.

```python
from lupaxa.contract_kit import ensures

@ensures(lambda result, values: len(result) == len(values))
@ensures(lambda result: result == sorted(result))
def sort_values(values):
    return sorted(values)
```

## Reusable Contracts

```python
from lupaxa.contract_kit.stdlib import between, integer

valid_port = integer() & between(1, 65535)
```

`argument="quantity"` sends that callable argument into the contract's first parameter. Applying the contract to one function does not change it for another.

## Conditional Contracts

`when` decides whether the contract runs. A false condition is a skip, not a pass and not a failure. An exception inside `when` is a predicate error, which is distinct from a violation.

[Workflow](workflow.md) covers capture, invariants, and inheritance.
[Async](async.md), [Generators](generators.md), and [Inheritance](inheritance.md) cover those execution models.
[Redaction](redaction.md) and [Extensions](extensions.md) cover diagnostics and added providers.
[Troubleshooting](troubleshooting.md) lists the failures that are easy to misread.
[Tips](tips.md) covers the limits of runtime checking.

</div>
