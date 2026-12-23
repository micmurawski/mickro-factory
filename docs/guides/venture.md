# The venture recipe

The [venture starter](../../src/mickro_factory/starters/venture) does research and development on a
goal that has a metric. It funds directions in rounds, like startups: several small bets, then more
experiments for the few that show evidence. Those that lose funding keep their work and their lessons.

```sh
fac new factory --starter venture
fac run factory/factory.py --id faster --budget 70
```

Its [README](../../src/mickro_factory/starters/venture/README.md) says what to prepare: a solution
that runs, an evaluator, a private holdout and a token for sandboxed agents. This page explains how it
works. To answer a question from sources instead, use [the research recipe](research.md).

```text
ready >> score the baseline >> thesis * approve >> scout
  >> (fund >> each direction: experiments, save >> collect >> score) × rounds
  >> finalists >> critic >> pick >> score on the holdout >> decide >> merge >> account >> report * approve
```

## Funding

| Round | Directions | Experiments each | Who gets in |
| --- | --- | --- | --- |
| 1 | 6 | 1 | every direction the scout proposed |
| 2 | 3 | 2 | the best scores of round 1 |
| holdout | 1 | none | the best score of round 2 that beats the margin and is not vetoed |

This is successive halving with venture capital names. `fund-N`, `finalists` and `pick` are functions:
a `Step` with a `Scripted` harness, because only a `Step` can write the task list the next `each`
runs over. Only a score from the round that just ended counts, so a direction whose round failed
cannot advance on an old one.

A direction ends its round as `ended`, `disproved`, `blocked` or `failed`. Only `ended` ones are
scored. One experiment is one agent turn in a new conversation; the direction's files are its memory.

## What makes a score trustworthy

- **A direction's code and its scoring are separate commands**, both sandboxed and without network. The
  first runs the solution. The outputs must be plain files. The second runs the evaluator, taken from
  the commit the run started from, so a direction's changes to it have no effect.
- **Directions are scored apart.** One cannot reach another's files or the recorded scores.
- **The baseline is scored on the same seeds.** The margin is two standard errors of the difference,
  from the baseline's own spread, or `MIN_MARGIN` if that is larger.
- **The holdout is used once.** Agents cannot read it, the solution sees only its inputs, and only the
  evaluator sees its answers. If the winner fails, nothing is merged and the runner-up is not tried.
- **The report must quote the measured verdict** word for word, or it goes back to its author.

These protect against mistakes and shortcuts. They are as strong as the
[sandbox](sandboxes.md): a container is a stronger wall than the default, Seatbelt or Bubblewrap.

## Where things are kept

| Place | Holds |
| --- | --- |
| `venture/` on the run's branch | thesis, lessons, result, defunded directions, report |
| `factory/<run-id>/saved/<direction>` | a direction's branch: its code, log and results so far |
| `<run>/venture/` beside the journal | endings and scores by round, and `.git` folders of cloned repositories |

Exploration brings back lessons, never code, so every direction starts from the same project. Files
over 5 MB are left out of a saved branch and listed in `DEFUNDED.md`; ignored files are not in it.

`LESSONS.md` is generated: one line per lesson, linking to the direction's own entries, which are only
ever added to. If an agent stopped before writing one, the end of its log takes its place.

## Budget

`LIMIT_USD` and `LIMIT_TOKENS` in `factory.py` end exploration: they are checked before each round and
between a direction's experiments, and the run goes on with what it has. The run's own
[budget](budgets.md) is the last resort, because reaching it ends the run without a report. Leave room
between them: directions finish the turn they are in, and turns that time out are not counted.

## Adapt it

- Change what an agent is told in `prompts/`, and the numbers at the top of `factory.py`.
- Give the critic another model family, to share fewer blind spots:
  `critic = agent("auditing", harness="codex", plugin=PLUGIN, allowed=READS)`.
- To approve each round's funding, put a `Human` after `Fund` in the loop that builds the line.

Ideas that are not built, such as pitches and an investment committee, are in
[a page of their own](../development/ideas/venture.md).
