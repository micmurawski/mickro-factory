# Runs and recovery

A run is one execution of one recipe against one Git repository. It has an id, a journal, and a
result branch. The journal records which units started and ended, their outcomes, conversations,
and reported costs. This gives `fac` enough information to continue work after an interruption.

## A run usually works in a worktree

With isolation enabled, the factory creates a worktree for the run on
`factory/<run-id>/main`. Agent changes are committed there; your current checkout stays on its
original branch. When the run finishes, compare or merge the result as you would any other branch.

```sh
fac run factory.py --id storefront
git diff main factory/storefront/main
```

The run id also names saved state under `~/.mickro-factory/runs/`. Choose an id when you want a
predictable branch and a run you can resume later. Use a new id for a genuinely new attempt.

## Resume replays completed work

Running `fac resume` continues the most recently stopped run. Finished units use their recorded
outcomes rather than repeating their agent calls. An interrupted agent continues its conversation
and checks the files it already changed. Work that was completed before the interruption remains
available.

The recipe, inputs, and workspace must match the recorded run. Loop limits can change between
attempts. Redoing an earlier step invalidates the later work that depended on it, because those
outcomes no longer describe the current files.

## Retry unfinished tasks

If a task was blocked or failed, resolve the reason first. Then use `fac retry` to put the task back
in the run and resume:

```sh
fac retry --id storefront tasks
fac resume
```

Only the selected unfinished tasks run again; successful tasks and their merges remain recorded.
If the run stopped due to a cost limit or harness usage limit, `fac resume` can continue when the
limit allows it.

## Watch progress from another terminal

```sh
fac list runs
fac list agents --id storefront
fac watch --id storefront code
fac top --id storefront
```

`fac top` gives an interactive view of task progress, attempts, conversations, and costs. Use
`fac stop --id storefront` to stop a run from another terminal. Ctrl-C and closing the terminal
also stop the local command; the journal keeps the run resumable.

## Related concepts

- [Artifacts and tasks](artifacts-and-tasks.md)
- [Costs and budgets](costs-and-budgets.md)
- [Resume and recover](../guides/resuming.md)
- [Files and directories](../reference/files.md)
