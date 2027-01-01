# Resume and recover

Stop a run any way you like: Ctrl-C, closing the window, `fac stop` from another terminal, a crash or
a reboot. Continue it with:

```sh
fac resume                    # the most recent unfinished run that is not running
fac resume --id shop          # a particular one
fac resume --budget 40        # with a new dollar limit (or --budget-tokens)
```

`fac resume` starts the run again with the recipe, working directory and limits it was started with
(kept in its `launch.json`). Running `fac run recipe.py --id shop` again does the same with the options
you give. A run that ended `done` cannot be run again; use another id.

## What happens on resume

- **Finished steps aren't repeated.** The journal records each step's outcome; resuming replays them
  and continues from the first step that did not finish.
- **Interrupted agents continue their own conversation.** They are told that their earlier work was
  interrupted, that files may be half-written and actions may have happened unseen, and to check the
  current state with `git status` and `git diff` before finishing.
- **No agent of the old run is left running.** Agent processes are tied to the run that started them,
  and a new attempt waits until the old ones are gone; containers a crashed run left behind are removed.
- **Steps that failed are tried again**, if the run ended there, since something may have been fixed
  meanwhile. A review that asked for changes is a result, and is kept.
- **A half-finished merge is undone.** If the run stopped while a task was merging, the merge is set
  aside in `git stash` and the task merges again.
- **Requests stay open.** A review you haven't answered is asked again; one you answered while the run
  was stopped counts.

Only one process can run a run at a time: a second one fails with "already active in another process".

## Run a step again

A step that ended without success is tried again on resume only if the run ended there. Once the flow
went on from it, its outcome is a result: an `each` that ended `incomplete` and was routed to
`Human("help")` stays incomplete however often you resume, and `help` asks again. To try it again after
fixing the cause, such as a task blocked on a permission or a missing fact:

```sh
fac review                    # answer help with b (block): the run stops, and stays resumable
fac retry --id shop           # list the steps that can run again: tasks
fac retry --id shop tasks
fac resume --id shop
```

`fac retry` forgets how the step ended, so the next resume runs it and everything after it. Within an
`each`, tasks that finished are replayed, merges included, and only the others run.
Don't approve `help` to get there: a run that ended `done` cannot be resumed.

The run must not be running. A step that never ended needs no retry: resuming continues it.

To run one task again, finished or not, name it as `each[task]`, or press `T` on it in `fac top`:

```sh
fac retry --id shop 'tasks[parser]'
```

It starts a new conversation in the task's worktree, which keeps its earlier work, and merges again.
The tasks that depend on it run again too, since what they built on may change, and so does every step
after the `each`. The other tasks are replayed.

## Open an agent's conversation

`fac resume` continues interrupted conversations by itself; you never need to give it a session id. To
ask an agent why it did something, or to continue its work by hand, open its conversation:

```sh
fac chat --id shop parser          # the latest conversation of task `parser`
fac chat --id shop parser/code     # that of one stage
```

It opens in the agent's own tool, directory and sandbox. It is refused while the agent is working,
since two at once would garble the conversation. If the task had not finished, `fac resume` continues
from where you left the conversation and the files. What you change in the worktree of a task that was
already merged is not merged again.

The ids are in the task files, `status.json` and `fac top`. They are the ids the tool itself uses, so
without a sandbox `claude --resume ID` in the task's worktree works too. Codex and Antigravity choose
theirs, so those appear once the agent has started. OpenCode's are the factory's own, with the `ses`
it insists on.

## What may change between attempts

The flow's shape, its inputs and its workspace must stay the same; otherwise resuming fails with "was
started with a different flow" (or inputs, or workspace). You may change:

- prompts, harness options, check commands and anything else that does not add, remove or rewire
  units;
- loop limits, `.limit(n)`: a loop that ended `exhausted` continues with more rounds;
- the budgets.

The harness is part of the recipe, so a run resumed with another harness starts its agents' old
conversations over: the work is picked up from the files, not from the conversation.

To start over with a changed flow, use a new `--id`.

## Runs started from Python

A run started with `factory.run(...)` has no `launch.json`. Resume it by running the same code again
with the same `run_id`:

```python
result = await factory.run({"idea": "A todo app"}, workspace="repo", run_id="shop")
```

Inputs given again must be the same; `inputs=None` reuses the ones the run started with.

## Retries and limits

- **Network and service errors** (overloaded, rate limited, connection reset, timed out) are retried
  in the same conversation after 10, 60 and 180 seconds. After that the step fails.
- **Usage limits** end the run with the status `usage limit`; see [budgets](budgets.md#usage-limits).
- **A step timing out** (`timeout=`, default one hour per turn) fails the step.

## Outside the workspace

An agent may have done something outside the workspace just before a crash, such as opening a pull
request. The interrupted-work note asks it to check; steps with side effects like that should say in
their prompt how to check first.

## Cleaning up

Runs live in `~/.mickro-factory/runs/<run-id>`, and their branches `factory/<run-id>/...` in your
repository. Both are kept until you remove them. Remove a finished run's worktrees with
`git worktree remove` (or `git worktree prune` after deleting the run directory), then its branches.
See [Files and directories](../reference/files.md).
