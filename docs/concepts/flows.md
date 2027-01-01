# Flows and control flow

A recipe is a plan written as Python expressions. It says which unit runs next, what should happen
when a unit needs revision, and where alternate outcomes go. Creating a `Step` or a `Flow` does not
start an agent. `fac run` executes the finished plan.

## Units are pieces of a plan

Each unit has a name and a job. A `Step` asks an agent to do work, a `Check` tests that work, a
`Human` waits for a decision, and a `Merge` integrates a task branch. `Pass` is a named placeholder.
`Flow` connects units into a complete recipe. The flow validator checks that the units have unique
names, that required inputs are available, and that every connection can be followed.

```python
from mickro_factory import Check, Claude, Flow, Step

Code = Step("code", Claude(), "Implement the feature and add tests.")
Tests = Check("tests", "pytest -q")

factory = Flow(Code * Tests)
```

Names identify units in progress output and commands such as `fac watch --id run-id code`. Give a
second use of the same unit a new name with `.named("other-name")`.

## Connect units with operators

| Expression | Meaning |
| --- | --- |
| `A >> B` | Run `B` after `A` ends with `done`. |
| `A * B` | Run `B` as a reviewer of `A`; if it returns `revise`, repeat `A` with the feedback. |
| `A - "name" >> B` | Run `B` when `A` ends with the named outcome. |
| `each(A, over="tasks")` | Run `A` once for each task in the `tasks` artifact. |
| `(A * B).limit(4)` | Run the worker/reviewer loop for no more than four rounds. |

`*` binds more tightly than `>>`. This expression:

```python
factory = Flow(Spec >> Code * Tests)
```

means `Spec`, then `Code` until `Tests` approves. It is not a loop around both `Spec` and `Code`.

Units can be composed into nested flows. For example, a task body can include a code/test loop and
then a merge loop:

```python
Build = Code * Tests
Tasks = each(Build * Merge(verify="pytest -q"), over="tasks", concurrency=3)
```

If the merge verification fails, the task returns to its worker. Other task branches are unaffected.

## Outcomes decide what happens next

Each unit ends with an outcome. Common statuses are:

- `done`: work finished or a reviewer approved it.
- `revise`: the reviewer found changes to make; its feedback returns to the worker.
- `blocked`: a person or agent needs outside help.
- `failed`: execution broke, such as a timeout or a command that could not start.
- `exhausted`: a loop used all of its rounds.
- `incomplete`: `each` finished while at least one task did not finish successfully.

A step can declare additional outcomes with `routes=["unclear"]`, then connect one with
`Triage - "unclear" >> AskForDetails`. A unit’s outcome without a matching route becomes the final
run outcome. That makes a blocked or incomplete run visible instead of silently skipping work.

## Validate the whole flow

The recipe is validated before its first turn. This catches missing inputs, duplicate unit names,
invalid routes, and loops whose reviewer cannot return `revise`.

```sh
fac check factory.py
```

The command prints the flow graph without starting an agent. See [write a recipe](../guides/recipes.md)
for the public options on each unit.

## Related concepts

- [Agent work and review](steps-and-reviews.md)
- [Artifacts and tasks](artifacts-and-tasks.md)
- [Runs and recovery](runs-and-recovery.md)
