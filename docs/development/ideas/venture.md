# Idea: what the venture recipe could become

[The venture recipe](../../guides/venture.md) funds R&D directions by measured score. This page keeps
what was considered and left out. **Nothing here is implemented.**

## Is funding in rounds worth it?

Not yet measured. The test:

1. Take 3 to 5 goals with a trusted metric and a holdout. Run 6 to 8 directions each to full depth,
   recording score and cost after every experiment.
2. Replay policies over those same records at equal cost: even split, random choice, funding rounds,
   and an investment committee, which pays for its own tokens.
3. Compare the holdout result of what each policy picks. Keep funding rounds only if they beat an even
   split on most goals, and add a committee only if it beats funding rounds.

Lessons and revivals change what directions do, so a replay cannot test them: compare live runs with
and without them. So few goals only show large effects.

## Left out until then

- **An investment committee** that weighs potential as well as scores, with **pitches**, **bridge
  rounds** and **pivots**. They add turns, and a founder who writes a pitch can oversell.
- **Automatic revival** of defunded directions, and new directions entering mid-run.
- **A Series A round** by default: one direction, four experiments, on a second, harder evaluator set.
  `WIDTH` and `DEPTH` allow the round already, but every round is scored on the same data.

## What the engine could add

The recipe reads the run's private files for these:

1. Spending, the run id and the base commit visible to `Check`s, and the task to command `Check`s.
2. Usage recorded for turns that time out or are cancelled. Today they count as nothing.

## Open questions

- Ranking by early score kills ideas that start slowly. Is one place reserved for an uncertain
  direction worth its cost?
- Should the critic use another harness by default?
