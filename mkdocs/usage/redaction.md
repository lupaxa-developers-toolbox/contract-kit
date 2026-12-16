<div class="lupaxa-page-card" markdown>

# Redaction

Violation records include argument values when diagnostics are on. Redact a name, or a type, when those values should not be stored.

```python
from lupaxa.contract_kit import custom_profile, enforcement

profile = custom_profile(redact_names=frozenset({"password"}), max_repr=80)

with enforcement(profile):
    sign_in("ada", "secret")
```

A redacted value is stored as `***`. The same rules apply to the returned value and to each captured `old` entry, including values nested inside a dictionary. `redact_paths` matches an attribute path such as `self.password` or `token`.
`redact_predicate` is a function of the path and the value. `max_repr` limits how much of any other value is kept. `max_capture` rejects a snapshot whose representation is longer than the limit. `max_violations` stops collection after that
many violations. `max_report` truncates a generated report.

## Where the Settings Come From

An `enforcement` block wins. After that, a scoped profile from `configure_scope` wins over the process default. The process default reads `CONTRACTKIT_PROFILE`, then `[tool.contractkit]` in the selected TOML file, then `full`.

`statistics`, `coverage`, `implicit_truth`, `max_repr`, and `redact_names` in that file apply to the built-in profile. They do not rewrite a profile you passed to `enforcement`.

`contractkit --config path.toml` selects the file for that process, and `contractkit run` passes the same path to the program.

## Effective Settings

`effective_configuration(func)` returns the profile that would be used for `func` and the name of the scope that selected it.

</div>
