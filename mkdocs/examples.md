<div class="lupaxa-page-card" markdown>

# Examples

## A Check that Passes

```python
from lupaxa.contract_kit import ensures, requires

@requires(lambda width: width > 0)
@requires(lambda height: height > 0)
@ensures(lambda result, width, height: result == width * height)
def calculate_area(width, height):
    return width * height

assert calculate_area(3, 4) == 12
```

Both preconditions run. The body runs only when they hold. The postcondition then checks the product.

## A Check that Fails

```python
from lupaxa.contract_kit.errors import PreconditionViolation

try:
    calculate_area(0, 4)
except PreconditionViolation as exc:
    print(exc.violation.category)
    print(exc.violation.message)
```

The category is `precondition`. The body did not run. `exc.violation` is the structured record: identifier, callable, profile, and the argument values that were not redacted.

## A Port Contract

```python
from lupaxa.contract_kit import requires
from lupaxa.contract_kit.stdlib import between, integer

@requires(integer() & between(1, 65535), argument="port")
def listen(port):
    return port
```

`listen(80)` passes. `listen(0)` fails the combined contract. Short-circuit evaluation stops an `and` at the first failed part unless the profile sets `comprehensive=True`.

## Monitor Instead of Raise

```python
from lupaxa.contract_kit import enforcement

with enforcement("monitor"):
    listen(0)
```

The call continues. The violation is collected for the report rather than raised.

</div>
