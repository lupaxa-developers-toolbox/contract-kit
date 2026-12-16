<div class="lupaxa-page-card" markdown>

# Reference

## Decorators

| Decorator          | Phase                                                            |
| ------------------ | ---------------------------------------------------------------- |
| `requires`         | Before the call. Failure skips the body when the handler raises. |
| `ensures`          | After a normal return. `result` is the return value.             |
| `invariant`        | Class consistency at the boundaries in Usage.                    |
| `capture`          | Snapshot named `old.<name>` before the call.                     |
| `raises`           | Permitted exception types. Other exceptions become violations.   |
| `ensures_on_error` | Guarantee after an exception, before it propagates.              |
| `yields`           | Each value a generator yields.                                   |
| `receives`         | Each value sent into a generator after it has started.           |
| `modifies`         | Named paths may change. Other public attributes may not.         |
| `unchanged`        | Paths that must compare equal to the capture.                    |

`attach` accepts `requires`, `ensures`, `raises`, `invariant`, `collection`, and `contracts`. It returns a new callable. `detach` returns the wrapped original.
`check(contract, value=...)` evaluates a precondition before a block and a postcondition after a normal exit.
`inspect_contracts` does not call the function. A state path may use attributes,
`[0]`, and `["key"]`. `[*]` and a trailing `.*` select every entry.

## Standard Contracts

`lupaxa.contract_kit.stdlib` builds reusable contracts. Call the factory: `positive()`, `between(1, 65535)`, `integer()`. Combine them with `&`, `|`, `^`, `~`, and `.implies()`.

Numerical factories reject `bool`. `NaN` fails every numerical comparison. Infinities match only when the signs match. Collection factories refuse a one-shot iterator unless `materialise=True`.

| Group       | Factories                                                                                                                                                                                                                                                                   |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Values      | `is_none`, `not_none`, `equal_to`, `not_equal_to`, `identical_to`, `instance_of`, `subclass_of`, `one_of`, `not_one_of`, `truthy`, `falsy`                                                                                                                                  |
| Numbers     | `positive`, `negative`, `non_negative`, `non_positive`, `zero`, `non_zero`, `integer`, `finite`, `between`, `greater_than`, `less_than`, `greater_or_equal`, `less_or_equal`, `multiple_of`, `divisible_by`, `approximately_equal`                                          |
| Collections | `empty`, `non_empty`, `length`, `minimum_length`, `maximum_length`, `unique`, `sorted`, `reverse_sorted`, `contains`, `contains_all`, `contains_any`, `subset_of`, `superset_of`, `disjoint_from`, `permutation_of`, `all_items`, `any_item`, `no_items`, `exactly_n_items` |
| Mappings    | `required_keys`, `prohibited_keys`, `permitted_keys`, `key_matches`, `value_matches`, `items_match`                                                                                                                                                                         |
| State       | `unchanged`, `changed`, `increased`, `decreased`, `increased_by`, `decreased_by`, `monotonic`, `preserved`, `equivalent`                                                                                                                                                    |
| Strings     | `min_length`, `max_length`, `prefix`, `suffix`, `matches`, `charset`, `normalised`                                                                                                                                                                                          |

Register another provider with `register_extension("predicate", name, factory)`. Extensions are not loaded from manifests.

## Configuration

Precedence is the active `enforcement` block, then a mandatory contract, then `CONTRACTKIT_PROFILE`, then `[tool.contractkit]` in the nearest `pyproject.toml`, then `full`.

Unknown keys warn. Set `strict = "error"` to fail instead. `effective` settings are the active profile's fields.

## Commands

| Command                                     | Result                                                                                  |
| ------------------------------------------- | --------------------------------------------------------------------------------------- |
| `contractkit scan PATH`                     | Declarations from source. The modules are not imported.                                 |
| `contractkit inspect MODULE`                | Runtime contracts. Importing the module can run it.                                     |
| `contractkit validate PATH`                 | Exit 3 when a confirmed definition error is found.                                      |
| `contractkit analyse PATH`                  | Findings, plus the analysis limit. Exit 4 on an error.                                  |
| `contractkit docs PATH`                     | Markdown, HTML, text, reStructuredText, or JSON.                                        |
| `contractkit manifest PATH`                 | A JSON manifest. Loading it does not execute predicates.                                |
| `contractkit compare OLD NEW`               | Compatibility classes. `--fail-on` selects which classes exit 8.                        |
| `contractkit coverage FILE`                 | Coverage JSON. `--minimum` exits 7 when the ratio is short.                             |
| `contractkit stats FILE`                    | A statistics report previously written as JSON.                                         |
| `contractkit merge A B`                     | Combined coverage or counters when the format version matches.                          |
| `contractkit run --profile NAME -- PROGRAM` | Runs the program with `CONTRACTKIT_PROFILE` set. The program's exit status is returned. |

Global flags come before the subcommand: `--quiet`, `--verbose`, `--colour` (`auto`, `always`, or `never`; `--color` is the same flag), `--format`, `--output`, `--config`, `--filter`, and `--version`.
`--filter` keeps records whose callable, decorator, identifier, or message contains the text.
A path of `-` reads standard input.

## Exit Codes

| Code | Meaning                                                 |
| ---- | ------------------------------------------------------- |
| 0    | Success.                                                |
| 2    | The command line could not be used.                     |
| 3    | Validation failed.                                      |
| 4    | Analysis reported an error.                             |
| 5    | Reserved for an execution failure reported by a caller. |
| 6    | A file could not be read or written.                    |
| 7    | Coverage is below the requested minimum.                |
| 8    | A compatibility policy matched.                         |
| 9    | The operation is not supported.                         |

## Exceptions

`ContractDefinitionError`, `ConfigurationError`, `InheritanceError`, and `CaptureError` describe setup. `PredicateEvaluationError` means the predicate raised. Violation types follow the phase: `PreconditionViolation`,
`PostconditionViolation`, `InvariantViolation`, `ExceptionContractViolation`, `ExceptionalPostconditionViolation`, `YieldViolation`, `ReceiveViolation`, and `StateModificationViolation`. `AggregateViolation`
carries more than one failure from the same phase.

## Testing

```python
from lupaxa.contract_kit.testing import expect_violation

with expect_violation(phase="precondition", contract="positive-amount"):
    process(-5)
```

The helper is a context manager. An installed copy also registers the pytest fixtures `expect_violation` and `expect_success`. Hypothesis is not required. Contract Kit does not turn an arbitrary predicate into a Hypothesis strategy.
Write the strategy for the inputs, then wrap the call with `expect_success` or `expect_violation`.

A Sphinx site can add `lupaxa.contract_kit.sphinx_ext` to `extensions` and use the `contractkit` directive with a source path. The directive prints the same text as `contractkit docs --format rst`.

JSON and text violations include the arguments, the return value, the captured `old` values, and the expected and actual values when those fields are present.
Coverage records `inactive` when `when` is false and `short-circuit` when a composite does not evaluate a later part.
`contractkit merge` adds counters, duration summaries, and the breakdowns by contract, category, callable, class, and module.

</div>
