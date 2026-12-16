<div class="lupaxa-page-card" markdown>

# Async

An async function is checked after its arguments are bound and again after the coroutine resolves. The postcondition sees the returned value. It does not see the coroutine object.

```python
from lupaxa.contract_kit import ensures

@ensures(lambda result: result == 3)
async def add(left, right):
    return left + right
```

## Cancellation

`asyncio.CancelledError` is a `BaseException`. Contract Kit does not turn it into a contract violation, and it does not swallow it. The same is true of `KeyboardInterrupt` and `SystemExit`.

## Async Predicates

A predicate that returns a coroutine is a predicate error in a synchronous check. Contract Kit does not start an event loop to evaluate it.

## Isolation

`enforcement` stores the active profile in a context variable. A task that enters a profile does not change the profile of another task. Captures belong to the call that made them.

</div>
