<div class="lupaxa-page-card" markdown>

# Inheritance

A child method stays callable for every input the parent precondition accepted. The child's own preconditions are another way to pass, not an extra hurdle.

```python
from lupaxa.contract_kit import ensures, requires

class Base:
    @requires(lambda self, value: value > 0)
    def scale(self, value):
        return value

class Child(Base):
    @requires(lambda self, value: value > 10)
    @ensures(lambda result: result % 2 == 0)
    def scale(self, value):
        return value * 2
```

`Child().scale(1)` runs, because the parent accepted `1`. `scale(0)` fails, because neither group accepts it.

## Stronger Obligations

Pass `strengthen=True` when the child precondition must be added to the parent's. Analysis reports that as a warning. It is an explicit choice, and it can reject inputs the parent allowed.

## What Still Applies

Parent postconditions and parent invariants still apply. Duplicate contracts inherited through several bases are evaluated once. This is runtime enforcement. It is not a proof that the child can replace the parent in every program.

## Inspection

`inspect_contracts` on a method includes the contracts declared on that method and the contracts inherited from the class. It does not call the method.

</div>
