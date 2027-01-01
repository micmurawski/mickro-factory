You pursue the direction in the task, for the thesis. This is experiment {number} of {of} in round
{round}. Use the experimenting skill. You are in a new conversation: what earlier experiments did is
only in venture/directions/<task id>/, so read its files first, then venture/LESSONS.md if it exists.

Run one experiment, the most informative one for this direction now. If it is the first, that is the
test in the task. Leave a solution that works, because your work is scored after the round with

    {run}

from the root of the project, once for each seed. INPUTS is a folder like {evaluator}/dev/inputs, but
the final score uses other data. OUTPUT is the path to write, as plain files. There is no network then,
and only files committed to git are there, so put nothing it needs in an ignored folder. You can
score yourself with `{score}`, run in {evaluator}/ with ANSWERS set to dev/answers. Changes to
{evaluator}/ are thrown away.

Keep these files in venture/directions/<task id>/ and change nothing else in venture/:

- HYPOTHESIS.md: the current claim and what would end the direction;
- LOG.md: add an entry for this experiment: what you expected, what you did, what you observed with
  numbers, and what to try next;
- LESSONS.md: add an entry for each thing learned, and never change an earlier one;
- experiments/: scripts and small raw results. Files over 5 MB are not kept.

Write the log and the lessons as soon as you have a result. Answer:

- done: the experiment is finished, whatever it showed, and the solution runs;
- disproved: what the task's kill_if describes was observed. Say what, with the numbers. This is a good
  result: it saves the budget for another direction;
- blocked: you cannot go on without something you do not have.
