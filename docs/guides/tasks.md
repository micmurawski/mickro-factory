# Split work into tasks

A planner writes a task list; `each` builds every task, in dependency order, each in its own git
worktree; `Merge` brings finished tasks into the result one at a time.

```python
from mickro_factory import Check, Claude, Flow, Merge, Step, TaskFile, each

Plan = Step(
    "plan",
    Claude(),
    "Split the work in GOAL.md into small tasks.",
    outputs={"tasks": TaskFile("tasks.json")},
)
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Do the task.", inputs=["task"])
Build = Code * Check("tests", "pytest -q")

factory = Flow(Plan >> each(Build * Merge(verify="pytest -q"), over="tasks", concurrency=3))
```

## Task lists

`TaskFile(path, model=Task)` is an output that must be a valid task list. Every task has:

| Field | Type | Rule |
| --- | --- | --- |
| `id` | text | Lowercase letters, digits and dashes, starting with a letter or digit; unique. |
| `title` | text | Optional short title (used in `tasks.md` summaries). |
| `goal` | text | Not empty. |
| `acceptance` | list of text | At least one item. |
| `depends_on` | list of ids | Optional. Every id must exist, and there must be no cycle. |

Unknown fields are errors, so a misspelt `depends_on` cannot vanish. If the list is invalid, the
problems go back to the planner as a repair turn.

In JSON (`TaskFile("tasks.json")`):

```json
[
  {"id": "parser", "goal": "Parse the config file", "acceptance": ["tests pass"], "depends_on": []},
  {"id": "cli", "goal": "Add the command line", "acceptance": ["--help works"], "depends_on": ["parser"]}
]
```

A path ending in `.md` is a Markdown task list, easier for people to review
(`TaskFile("tasks.md")`):

```markdown
# Plan

Anything before the first task is ignored, so the planner can explain the plan here.

## parser

Parse the config file.

**Acceptance:**
- tests pass

**Depends on:** none

## cli

Add the command line.

**Acceptance:**
- --help works

**Depends on:** parser
```

Each `##` heading is a task id (optionally `## <id>: <title>`), the text under it that is not a
field is the goal, and the bold labels are the other fields. A list field takes bullets or
comma-separated text; `none`, `-` or `n/a` is an empty list. Headings inside code fences are ignored.
The planner is told this format in its prompt.

A path without `.json` or `.md` (`TaskFile("tasks")` or `TaskFile("tasks/")`) is a **task directory**:

```text
tasks/
├── tasks.md         generated index: titles, ids, links, and Depends on (topologically sorted)
├── task-parser.md   full details for task `parser`
└── task-cli.md      full details for task `cli`
```

The planner writes one `task-<id>.md` file per task (starting with `# <short title>`, then the
goal and bold fields). Once all files pass validation, mickro-factory topologically sorts the graph
and generates `tasks/tasks.md` automatically. Every task file in the folder is part of the plan, so a
planner that revises it deletes the files of tasks it drops. When a new run plans into a folder that
an earlier run generated, the old task files are removed first; a folder without a generated
`tasks.md` is left alone.

## Progress of each task

While tasks run, `plans/<each>/` in the [run directory](../reference/files.md) holds a live copy of
`tasks.md` and of every `task-<id>.md`, in whatever format the plan was written. They add each task's
state, stage, round, time and cost, and:

- **What the agent reports.** An agent that works on a task (a `Step` inside `each` with
  `inputs=["task"]` that is neither a reviewer nor interactive) is asked to say how far it is, on
  lines of their own:

  ```text
  PROGRESS: the parser is done, error messages are next
  PROGRESS [x] 2: test_empty_file passes
  PROGRESS [ ] 2: broken by the last change
  ```

  The factory ticks the acceptance criteria and adds the notes to the file. These are the agent's
  claims: they decide nothing. Checks, reviewers and people do.
- **Its sessions.** The id of the latest conversation of each stage, and the `fac chat` command that
  [opens it](resuming.md#open-an-agents-conversation).

Agents never write these files themselves, and nothing is written to the plan in your repository: each
task works on its own branch, so progress kept there would conflict in every merge and end up in the
pull request. [`fac top`](watching.md#browse-a-run-fac-top) shows the same progress per task.

## Your own task fields

Subclass `Task` and pass the model to both `TaskFile` and `each`:

```python
from mickro_factory import Claude, Flow, Merge, Step, Task, TaskFile, each


class SliceTask(Task):
    interfaces: tuple[str, ...] = ()


Plan = Step("plan", Claude(), "Split SPEC.md into tasks.", outputs={"tasks": TaskFile("tasks.md", SliceTask)})
Code = Step("code", Claude(), "Do the task.", inputs=["task"])

factory = Flow(Plan >> each(Code * Merge(), over="tasks", model=SliceTask))
```

In Markdown, a field's label is its name with underscores as spaces, capitalised: `**Interfaces:**`,
`**Depends on:**`. Optional fields are marked so in the format the planner sees.

## each

```python
each(body, *, over, concurrency=1, isolation="worktree", model=Task, name=None)
```

- `over` names the task list artifact. It must be produced on every route to `each`.
- `body` runs once per task and receives the task as the input `"task"` (its fields as a dict).
- A task starts when every task it depends on is `done`. Up to `concurrency` tasks run at once.
- A task whose dependency did not end `done` is `blocked` ("waiting for ...") and never starts.
- `each` ends `done` when every task is done, and `incomplete` otherwise, with one line per task as
  feedback. Route it: `Tasks - "incomplete" >> Human("help")`. To run the unfinished tasks again
  later, keeping the finished ones, see [run a step again](resuming.md#run-a-step-again).
- `name` defaults to `over`.

With `isolation="worktree"` every task works in its own worktree under the run directory, on the
branch `factory/<run-id>/<each>-<task>-<hash>`, starting from the integration branch as it is when the
task starts, so it includes the tasks merged before it.
Anything earlier steps left uncommitted is committed first, so tasks see it. Worktree isolation needs a
git run: `isolate=False` (`fac run --in-place`) refuses it.

With `isolation="shared"` all tasks work in the same workspace. Use it with `concurrency=1`, or for
tasks that cannot conflict. `Merge` is not available there.

## Merge

```python
Merge(name="merge", verify=None, timeout=900, sandbox=None)
```

Use `Merge` as the reviewer of a task's work, `Build * Merge()`, so the agent fixes what goes wrong.
One task merges at a time:

1. The task's changes are committed in its worktree. Unresolved conflict markers, or a nested git
   repository, send the work back (`revise`). A submodule the base commit records is not a nested
   repository: a test command may check it out. Git never looks inside it, and it keeps the commit
   the base records.
2. Newer work on the integration branch is merged into the task first, so conflicts are fixed in the
   task's worktree. A conflict sends the task back to its agent with the files to resolve.
3. `verify`, if given, runs on the combined code. If it fails, the agent gets the output.
4. The integration branch is fast-forwarded to the task.

When every task is in, the integration branch `factory/<run-id>/main` holds the result.

## Ordering tasks well

The planner decides how good the schedule is. Prompts that work well ask for:

- small tasks with testable acceptance criteria;
- real dependencies only, and a dependency between tasks that would change the same file, so they
  don't conflict;
- risky and foundational work first.

The [SDLC starter](../../src/mickro_factory/starters/sdlc) has a planner prompt, a plan reviewer, and a `SliceTask`
with interfaces between tasks built at the same time; see [The SDLC recipe](sdlc.md).
