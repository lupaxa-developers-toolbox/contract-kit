<div class="lupaxa-page-card" markdown>

# Generators

`@yields` checks each value the generator produces. Calling the function does not pull the first value. The first check runs on the first `next`, `send`, or `__anext__`.

```python
from lupaxa.contract_kit import yields

@yields(lambda value: value >= 0)
def numbers():
    yield 1
    yield 2
```

The predicate may name the yielded value `value` or `yielded`.

## Values Sent In

`@receives` checks a value passed to `send` or `asend` after the generator has started. The priming `next` is not a received value. A failing receive contract does not deliver that value to the body.

```python
from lupaxa.contract_kit import receives, yields

@receives(lambda value: value > 0)
@yields(lambda value: value >= 0)
def running_total():
    total = 0
    while True:
        total += yield total
```

The predicate may name the sent value `value` or `sent`.

## Close and Throw

The wrapper forwards `close` and `throw` to the inner generator, and `aclose` and `athrow` to an async generator. `close` on a generator that has not started does not run the body.

## Completion

A normal `return` inside the generator is available to postconditions as `result`. An async generator's completion follows the usual `StopAsyncIteration` rule.

## Laziness

The wrapper does not ask the inner generator for the next value in order to check the current one. A one-shot iterator passed to a collection contract is refused unless that contract was built with `materialise=True`.

</div>
