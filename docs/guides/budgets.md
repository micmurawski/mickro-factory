# Budget tokens and dollars

Every agent turn is counted in **tokens**, and in **dollars** when its price is known. A run can stop
at a limit in either, or both.

```sh
fac run factory.py --budget 20                  # stop starting agent turns after $20
fac run factory.py --budget-tokens 5000000      # or after 5M tokens
fac run factory.py --budget 20 --budget-tokens 5000000
```

From Python: `factory.run(budget_usd=20, budget_tokens=5_000_000)`.

## What is counted

- **Tokens**: everything the model read, cached or not, plus what it wrote, as the harness reports
  them. For Claude Code this includes subagents' models. Every harness reports tokens, so a token
  budget covers every turn.
- **Dollars**: Claude Code and OpenCode report each turn's cost. Codex and Antigravity report only
  tokens; their turns have a dollar cost when you give the harness a price, in USD per million input
  and output tokens:

```python
from mickro_factory import Antigravity, Codex

coder = Codex(price=(1.25, 10.0))     # (input, output) in USD per million tokens
reviewer = Antigravity(price=(1.25, 10.0))
```

Use your model's own prices; these numbers are only an example. Cached input is counted at the input
price, so the result is an upper bound. Without a price, those
turns count towards a token budget but not a dollar budget, and `fac run --budget` says so when it
starts:

```text
Note: code report tokens, not dollars, and do not count towards the dollar budget. Give the harness
a price=(input, output) per million tokens, or a token budget.
```

## Reading costs

The progress display, `fac list` and `fac top` show costs as `$0.42 · 152k tok`. A `+`, as in
`$0.42+`, means some turns used tokens of an unknown price, so the real dollar cost is higher. A cost
with only tokens, such as `152k tok`, means no turn had a known price. The live display and `fac top`
show the run's total followed by its limits, such as `of $20.00 · 2.0M tok`.

`RunResult.cost_usd` is the dollars of the turns whose price is known, and `RunResult.tokens` every
token.

## When a budget is reached

Budgets are checked before each agent turn, so a run can go slightly over: a turn that starts below
the limit can end above it. When a check fails, the run stops, interrupting agents that are still
working, and ends with the status `budget`:

```text
✗ budget  Used 1.0k of 500 tokens
  To continue, run again with id "tight"
```

Continue it with a higher limit; the journal keeps what was spent, so the new limit is for the whole
run:

```sh
fac resume --id tight --budget-tokens 100000
```

`fac resume` keeps the limits the run started with unless you give new ones.

## Usage limits

If the harness account cannot run agents for now (Claude's usage limit, a Codex or Antigravity
quota), the run ends with the status `usage limit`, and the message says when the limit resets if the
harness reports it. Resume it then with `fac resume`. Network errors and overloaded services are
different: they are retried in the same conversation after 10, 60 and 180 seconds.
