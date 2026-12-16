<p align="center">
  <a href="https://github.com/lupaxa-developers-toolbox">
    <img src="https://raw.githubusercontent.com/the-lupaxa-project/brand-assets/master/logos/organisations/developers-toolbox/readme-logo.png" alt="Developers Toolbox" />
  </a>
</p>

<h1 align="center">Contract Kit</h1>

Contract Kit is a Design by Contract library for Python. Decorate functions, methods, and classes with preconditions, postconditions, invariants, and the other behavioural checks in this package. The same engine serves the `contractkit`
command and the `lupaxa.contract_kit` library. It runs locally and does not call a network service.

> **Note:** Runtime contracts do not replace tests, type checkers, input validation, or security checks. Disabled enforcement skips predicate evaluation. Mandatory contracts still run.

## Install

Requires Python 3.11 or newer.

```bash
pip install lupaxa-contract-kit
```

## Quick Start

A precondition runs after arguments are bound and before the function. A postcondition sees the return value as `result`.

```python
from lupaxa.contract_kit import ensures, requires

@requires(lambda amount: amount > 0)
@ensures(lambda result: result >= 0)
def process(amount):
    return amount
```

`process(0)` raises `PreconditionViolation` and does not call `process`. `with enforcement("disabled")` calls the function and skips the checks.

## What it Checks

- Preconditions, postconditions, and class invariants
- Permitted exceptions and exceptional postconditions
- Captured original state, through `old.name`
- Permitted modifications and paths that must stay unchanged
- Reusable contracts, logical composition, and activation conditions
- Inherited contracts, with preconditions weakened across a class hierarchy
- Synchronous functions, coroutines, and generators

## Profiles

| Profile      | Behaviour                                                         |
| ------------ | ----------------------------------------------------------------- |
| `full`       | Evaluate enabled contracts and raise on failure.                  |
| `production` | Evaluate contracts tagged `production`, plus mandatory contracts. |
| `monitor`    | Record violations and continue.                                   |
| `disabled`   | Skip evaluation except for mandatory contracts.                   |
| custom       | A `Profile` you build with `custom_profile`.                      |

```python
from lupaxa.contract_kit import enforcement

with enforcement("monitor"):
    process(0)
```

The active `enforcement` block wins over `CONTRACTKIT_PROFILE` and `[tool.contractkit]` in `pyproject.toml`.

## Command Line

```bash
contractkit scan ./src
contractkit validate ./src
contractkit analyse ./src
contractkit docs ./src --format markdown
contractkit manifest ./src --output contracts.json
contractkit compare old.json new.json
contractkit run --profile full -- python application.py
```

Exit codes: `0` success, `2` usage, `3` validation, `4` analysis, `5` the program's own status is returned by `run`, `6` file, `7` coverage threshold, `8` compatibility policy, `9` unsupported.

## Documentation

The documentation site is <https://contract-kit.thelupaxaproject.org/>. The same pages live in `mkdocs/`.

- [Home](mkdocs/index.md)
- [Getting Started](mkdocs/getting-started.md)
- [Usage](mkdocs/usage/index.md)
- [Reference](mkdocs/reference.md)
- [Examples](mkdocs/examples.md)

<a href="https://github.com/the-lupaxa-project">
  <img src="https://raw.githubusercontent.com/the-lupaxa-project/brand-assets/master/logos/components/footer-for-child-orgs.svg" alt="The Lupaxa Project Footer" width="100%" />
</a>
