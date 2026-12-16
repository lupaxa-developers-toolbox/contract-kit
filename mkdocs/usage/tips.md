<div class="lupaxa-page-card" markdown>

# Tips

## Security

Contracts are optional application checks. They are not authorisation, and they are not a sandbox. Predicates and extensions are executable Python. A manifest stores predicate source as text and does not run it.

## Diagnostics

Violations carry the contract id, the callable, the profile, and the values that were available. Redact an argument by name or by type with `custom_profile(redact_names=frozenset({"password"}))`. Redacted values are stored as `***`.

## Coverage and Statistics

`monitor` turns both on. Coverage counts a contract as evaluated when it passes, fails, or is skipped. The denominator is the set of contracts seen in that snapshot, and the report says so. Merge JSON reports only when `format_version` matches.

## Compatibility

`contractkit compare` classifies added postconditions as a strengthened guarantee and added preconditions as potentially breaking. A predicate whose source text changed is `unknown`. Equivalent logic written differently is not called incompatible.

## Overhead

A disabled profile returns the original callable without evaluating predicates. Keep contracts mandatory only when you mean that. Hooks with no listeners return immediately.

## Known Limits

- It does not exhaust an iterator to validate it. Pass a concrete collection or `materialise=True`.
- Analysis does not decide whether an arbitrary predicate can be true.
- `@modifies` and `@unchanged` report the paths they were given. A write outside those paths can still happen.

</div>
