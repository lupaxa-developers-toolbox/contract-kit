<div class="lupaxa-page-card" markdown>

# Troubleshooting

## The Body Ran

A failed postcondition means the function already ran. Contract Kit does not roll the changes back. A failed precondition, under the `raise` handler, does not run the body.

## The Check Was Skipped

`when` returning false is a skip. A disabled profile also skips the check, except for a contract marked `mandatory=True`. A callable, class, module, or package scope installed with `configure_scope` can disable the checks for that name
only.

## The Generator Did Not Start

The wrapper does not pull a value until you iterate. `close` before the first `next` does not run the generator body.

## Analysis Did Not Fail the Build

`contractkit analyse` exits 4 for a confirmed error: a duplicate identifier, a missing `old.name` capture, or a predicate parameter that is not an argument of the function. A stronger precondition, an unused capture, and an unresolved
decorator are warnings. The command also reports that it does not decide whether an arbitrary predicate can be true.

## Comparison Says Unknown

Two predicates with different source text are `unknown` unless a supported rule applies. A removed invariant is `breaking`. A `between` precondition that becomes a narrower interval is `breaking`. A wider interval is a weakened obligation.
Moving a decorator to another line is not treated as a removal.

## A Change Was Restored

`@modifies` and `@unchanged` compare the named paths at the start and end of the call. A value that changes and is put back before the check is not reported.

</div>
