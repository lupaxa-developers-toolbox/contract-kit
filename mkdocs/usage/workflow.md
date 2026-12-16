<div class="lupaxa-page-card" markdown>

# Workflow

## Capture Original State

`old` is the snapshot for this call only. Another thread or task does not see it. The snapshot is read-only. If the requested copy fails, Contract Kit raises `CaptureError` and does not pretend the live object is a snapshot.

```python
from lupaxa.contract_kit import capture, ensures

@capture("length", lambda items: len(items))
@ensures(lambda items, old: len(items) == old.length + 1)
def append_item(items, item):
    items.append(item)
```

Strategies are `direct`, `reference`, `shallow`, `deep`, `fingerprint`, and `custom`. `reference` keeps the object itself and is not an independent copy.

## Invariants

An invariant is checked after a successful `__init__`, on entry to a public method, and on the way out. Nested calls on the same object wait until the outermost call finishes, so a method may pass through an invalid state on the way to a
valid one. Private methods whose names start with `_` are not wrapped.

```python
from lupaxa.contract_kit import invariant, validate_invariants

@invariant(lambda self: self.value >= 0)
class Counter:
    def __init__(self):
        self.value = 0

    def add(self, amount):
        self.value += amount

validate_invariants(Counter())
```

## Inheritance

A child method stays callable for inputs the parent accepted. Child preconditions are an alternative group, not an extra restriction, unless you pass `strengthen=True`. Postconditions and invariants from the parent still apply. That is
runtime enforcement, not a formal proof of substitutability.

## Exceptions and Generators

`@raises(ValueError)` lets `ValueError` propagate. Any other `Exception` becomes `ExceptionContractViolation`, and the original exception stays on the violation and as `__cause__`. `KeyboardInterrupt`, `SystemExit`, `GeneratorExit`, and
`asyncio.CancelledError` are not rewritten.

`@yields` checks each yielded value and does not pull the next value on its own. Async postconditions see the awaited result, not the coroutine object.

## Modification

`@modifies("self.balance")` allows that attribute to change and reports a change to any other public attribute of `self`. `@unchanged("self.configuration")` compares that path with the value captured on entry. A change that is undone before
the check is not reported. These checks name the paths they watch. They do not claim the function is free of every other effect.

</div>
