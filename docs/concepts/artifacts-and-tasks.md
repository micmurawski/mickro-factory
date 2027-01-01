# Artifacts and tasks

Artifacts are named values that connect units. A recipe can take a run input, such as an idea, or a
file written by an earlier step. Names let the recipe describe which work depends on which files.

## Pass named files between steps

Declare an output where it is written and an input where it is read:

```python
Spec = Step(
    "spec",
    Claude(),
    "Write SPEC.md for the requested feature.",
    inputs=["idea"],
    outputs={"spec": "SPEC.md"},
)
Code = Step("code", Claude(), "Implement the spec.", inputs=["spec"])
factory = Flow(Spec >> Code)
```

The artifact name (`"spec"`) is how the recipe refers to the value. The file path (`"SPEC.md"`) is
relative to the step’s workspace. Structured outputs use `JsonFile` or `TaskFile` to validate their
contents, not just their existence.

Before a step starts, the flow validator checks that its inputs are available on every route that
can reach it. This catches a missing `inputs=[...]` producer before an agent runs. When an output
passes validation, mickro-factory snapshots it into the run’s artifacts directory. A later edit to
the workspace does not silently change the artifact that was already reviewed.

## A task list is a plan with dependencies

`TaskFile` accepts a JSON array or a Markdown task list. Each task has an `id`, a `goal`, acceptance
criteria, and optional `depends_on` ids. The task id is a stable path-like name used for branches
and reports; it must be unique and valid. Unknown dependencies and cycles make the plan invalid.

```json
[
  {"id": "parser", "goal": "Parse the config", "acceptance": ["valid input works"]},
  {"id": "cli", "goal": "Add the command", "acceptance": ["--help works"], "depends_on": ["parser"]}
]
```

`each(body, over="tasks")` starts a task when all of its dependencies are done. Independent tasks
can run at the same time, up to `concurrency`. A task whose dependency did not finish is marked
blocked and never starts.

## Task work is isolated and integrated in order

By default, each task gets its own Git worktree and branch. This lets independent tasks edit the
same repository at the same time without sharing a working directory. `Merge()` brings a completed
task branch into the integration branch one at a time.

The merge can run a verification command. If the branch conflicts or the verification fails, the
task is sent back to its worker with feedback. A task that cannot finish stays visible in the final
result; the factory does not treat the whole plan as complete when only some tasks are done.

```python
Plan = Step("plan", Claude(), "Split the goal into tasks.", outputs={"tasks": TaskFile("tasks.md")})
Code = Step("code", Claude(), "Complete this task.", inputs=["task"])
Tasks = each(Code * Check("tests", "pytest -q") * Merge(verify="pytest -q"), over="tasks", concurrency=3)
factory = Flow(Plan >> Tasks)
```

Use the task guide for Markdown syntax, custom task fields, dependency rules, and retrying an
unfinished task.

## Related concepts

- [Flows and control flow](flows.md)
- [Runs and recovery](runs-and-recovery.md)
- [Split work into tasks](../guides/tasks.md)
- [Files and directories](../reference/files.md)
