<div class="lupaxa-page-card" markdown>

# Getting Started

Contract Kit adds behavioural checks to ordinary Python. A decorator names the promise. The predicate is a function, a lambda, or a reusable contract.

## Requirements

- Python 3.11 or newer
- No required third-party packages

## Install

```bash
pip install lupaxa-contract-kit
```

Import the package as `lupaxa.contract_kit`. The console script is `contractkit`.

## First Contract

```python
from lupaxa.contract_kit import ensures, requires

@requires(lambda amount: amount > 0)
@ensures(lambda result: result >= 0)
def process(amount):
    return amount
```

`process(2)` returns `2`. `process(0)` raises `PreconditionViolation` and does not run the body. A failed postcondition means the body already ran. Contract Kit does not roll those changes back.

## Turn Checks Off

```python
from lupaxa.contract_kit import enforcement

with enforcement("disabled"):
    process(-1)
```

Disabled enforcement does not bind arguments for a check, does not capture state, and does not build a diagnostic. A contract marked `mandatory=True` still runs.

## Where to Read Next

[Usage](usage/index.md) walks through capture, invariants, and inheritance.
[Reference](reference.md) lists the decorators, the standard contracts, and the command-line exit codes.
[Examples](examples.md) shows a success and a violation side by side.

</div>
