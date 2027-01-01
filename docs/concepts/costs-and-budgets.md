# Costs and budgets

Every agent turn can report tokens. Some harnesses also report a dollar cost. The run view shows
both so you can see usage even when a provider’s price is unknown. A `+` after a dollar total means
some turns used tokens whose price could not be calculated.

## Token counts and dollar amounts

Token counts include what the model read, cached or not, and what it wrote. Claude Code and OpenCode
report dollar usage directly. Codex and Antigravity can report dollar estimates when you provide a
price per million input and output tokens:

```python
Codex(price=(1.25, 10.0))
```

The price is a configuration assumption for budgeting, not a billing statement. Without a configured
price, those turns still count against a token budget.

## Limit a run

The CLI accepts a dollar budget, a token budget, or both:

```sh
fac run factory.py --budget 20
fac run factory.py --budget-tokens 5000000
fac run factory.py --budget 20 --budget-tokens 5000000
```

Budgets are checked before each agent turn. A turn that starts below the limit can finish above it,
so the limit is a guard on starting more agent work rather than a hard cap on provider charges. When
the run reaches a limit, it records a `budget` outcome. Resume with a higher limit when you choose
to continue; the new limit applies to the whole run, including earlier turns.

## Budget a recipe deliberately

Use small first runs to learn the cost of the prompts and harnesses you chose. Leave room for
revision loops: one change may require several code, check, and review rounds. For task factories,
parallelism affects how quickly turns start and how much work is already in flight when a limit is
reached.

You can also budget a subflow with the Python `Budget` unit. Use that when one stage needs its own
limit within a larger run. See the [budget guide](../guides/budgets.md) for examples and the exact
options.

## Related concepts

- [Runs and recovery](runs-and-recovery.md)
- [Harnesses and sandboxes](harnesses-and-sandboxes.md)
- [Budget tokens and dollars](../guides/budgets.md)
