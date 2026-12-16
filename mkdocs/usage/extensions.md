<div class="lupaxa-page-card" markdown>

# Extensions

`register_extension(kind, name, extension)` stores an extension. The engine calls these kinds: `formatter` while rendering a violation, `analysis` while analysing source, `predicate` through `resolve_predicate`, `capture` for a snapshot
strategy, and `compare` for a comparison strategy. Manifests do not load extensions, and importing a collection does not run predicate text.

## Collections

`ContractCollection` groups reusable contracts. `export_collection` writes their names, categories, and predicate source. `load_collection` rebuilds that description and does not turn the source back into a callable. `register_collection`
makes the live collection available to `get_collection`.

</div>
