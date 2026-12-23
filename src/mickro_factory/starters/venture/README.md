# Venture: R&D within a budget

A goal with a metric goes in. Several directions are funded in rounds, like startups: many small bets,
then more experiments for those that show evidence. The winner is validated on data no agent has
seen, and merged. Every other direction keeps its work and its lessons.

```sh
fac run factory/factory.py --id faster --budget 70
```

`fac new factory --starter venture` copies this folder as `factory/`.

**It needs a metric you already trust.** Funding follows the score, so with a poor one it steers
wrongly. Building an evaluator is a project of its own, to finish first.

## Before the first run

1. **A solution that runs**, committed. `RUN` in `factory.py` runs it from the root of the project: it
   reads the folder `$INPUTS` and writes `$OUTPUT`, a file or a folder, using `$SEED`.
2. **An evaluator**, committed in `evaluator/`: your scoring code, `dev/inputs/` and `dev/answers/`.
   `SCORE` runs in that folder, compares `$OUTPUT` with `$ANSWERS` and prints one number.
3. **A holdout** outside the repository, with its own `inputs/` and `answers/`. Its place is
   `~/venture-holdout`, or `MF_HOLDOUT`.
4. **A token for the sandboxed agents** in `~/.config/factory.env`, or `MF_ENV_FILE`: run
   `claude setup-token` and save it as `CLAUDE_CODE_OAUTH_TOKEN=...`.

The score must be computed from the output. A speed that the solution reports about itself is a claim,
not a measurement. Solutions run without network, in a fresh checkout: ignored files are not there.

A run that lacks one of these stops before any agent starts.

## What happens

| Stage | What happens | You | Writes, in `venture/` |
| --- | --- | --- | --- |
| baseline | your project is scored as it is; its spread between seeds sets the margin | | `BASELINE.md` |
| thesis | an agent interviews you about the goal, the limits and what counts as cheating | answer, approve | `THESIS.md` |
| scout | up to 6 directions, each with a hypothesis, a cheap test and a kill criterion | | `directions.json` |
| round 1 | 6 directions, one experiment each | | `LESSONS.md`, `directions/<id>/` |
| round 2 | the best 3, two experiments each | | the same |
| critic | looks for leaks and cheating in every direction that beats the margin; may veto | | `vetoes.json` |
| validation | the best one left is scored once on the holdout, and merged if it beats the baseline by the margin | | `RESULT.md`, `DEFUNDED.md` |
| report | what was found, what was ruled out, what to fund next | approve | `REPORT.md` |

Agents do the research. Code does the funding, the scoring and the accounts, so nobody can argue their
way into a round.

## Defunded, not deleted

`venture/DEFUNDED.md` lists every direction that stopped, why, what it cost, and the branch
`factory/<run-id>/saved/<direction>` that holds its work. *Outcompeted* and *stopped* ones may still
be right. To fund one again, start a new run from your project and name its branch in the interview:
agents can read it with git.

**Use a new holdout for the next run.** Once a result on it has been seen, it is no longer unseen.

`venture/LESSONS.md` has one line for every lesson, from failed directions too. Commit it to your
project and the next run's scout reads it.

## Make it yours

At the top of `factory.py`:

- `RUN`, `SCORE`, `EVALUATOR`, `SEEDS`, `TIMEOUT`, `HIGHER_IS_BETTER` describe your metric. `MIN_MARGIN`
  is the smallest gain worth having. If your baseline scores the same for every seed, set it: the
  margin is otherwise zero.
- `WIDTH` and `DEPTH` are the directions and the experiments of each round. They may have more rounds:
  `(6, 3, 1)` and `(1, 2, 4)` add a third.
- `LIMIT_USD` and `LIMIT_TOKENS` end exploration and go on to the report. Keep them below the run's
  `--budget`, which ends the run without one.
- `SANDBOX` is macOS's Seatbelt, or Bubblewrap on Linux. `Docker(...)` works too; `Host()` is refused.
- `HARNESS`, or `MF_HARNESS`, is the tool that runs the agents.

## Limits

- An experiment is a whole agent session, often a million tokens or more. The default is 12 of them.
- The spending limits are soft: directions finish the experiment they are in. Turns that time out are
  not counted.
- One experiment is noisy evidence, so an idea that starts slowly can lose its place.
- Do not use `fac retry` on an earlier round: later rounds would run again over their old files.
- Each run keeps about 20 worktrees until you remove them.

## Skills

Each agent gets at most one skill, from `plugin/`. `experimenting` is for the experiments, `auditing`
for the critic.
