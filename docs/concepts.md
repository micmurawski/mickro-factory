# Concepts

Every concept in `mickro-factory`, kept in step with the code. Each describes the idea first and names
the Python type where there is one.

## The factory

```mermaid
flowchart LR
    idea([idea]) --> plan[plan]
    plan --> approve(["approve-plan"])
    approve -. revise .-> plan
    approve --> each
    subgraph each["each task in tasks"]
        code[code] --> tests[tests]
        tests -. revise .-> code
        tests --> merge[merge]
        merge -. revise .-> code
    end
    each --> final[final check]
    each -->|incomplete| help(["help"])
```

A **factory** is an assembly line for code: agents do the work, checks and reviewers judge it, people
approve at the points that matter, and work that isn't good enough goes back with feedback. A
**recipe** is the Python file that describes one factory as a `Flow`. A **run** is one execution of a
recipe against a git repository.

## Read a concept in more depth

- [Flows and control flow](concepts/flows.md): units, operators, routing, and outcomes.
- [Agent work and review](concepts/steps-and-reviews.md): turns, checks, feedback loops, and people.
- [Artifacts and tasks](concepts/artifacts-and-tasks.md): passing files, planning work, dependencies,
  and task worktrees.
- [Runs and recovery](concepts/runs-and-recovery.md): branches, journals, replay, and resuming.
- [Harnesses and sandboxes](concepts/harnesses-and-sandboxes.md): agent tools, permissions, and
  execution boundaries.
- [Costs and budgets](concepts/costs-and-budgets.md): token counts, dollar estimates, and run limits.

## Units

A **unit** is anything that runs and ends with an [outcome](#outcomes). Units are immutable
descriptions: building one runs nothing. Every unit has a **name** made of letters, digits and
`_ . + -`, unique within its flow.

| Unit | What it does | Can end with |
| --- | --- | --- |
| `Step` | One agent turn in a [harness](#harnesses), with a prompt, inputs and outputs. | `done`, `blocked`, its `routes`, `failed`; `revise` when it reviews |
| `Check` | A shell command (exit 0 passes) or a Python function that returns a list of problems (empty passes). | `done`, `revise`, `failed` |
| `Human` | A person approves, asks for changes or blocks, in a terminal window. | `done`, `revise`, `blocked`, `failed` |
| `Merge` | Brings a task's branch into the integration branch, inside `each`. | `done`, `revise`, `failed` |
| `Pass` | A placeholder that does nothing and is done. | `done` |
| `Loop` | `worker * reviewer`: repeats until the reviewer approves (see [operators](#operators)). | the worker's and reviewer's outcomes, `exhausted`; never `revise` |
| `Each` | Runs a body once per task, in dependency order (see [tasks](#tasks)). | `done`, `incomplete`, `failed` |
| `Flow` | Connected expressions, validated as a whole. A flow is itself a unit, so flows nest. | every outcome without a route; `exhausted` if it has a cycle |

To use one definition twice in a flow, give the copy another name with `.named("other")`.

## Operators

| Expression | Meaning |
| --- | --- |
| `A >> B` | When A ends `done`, run B. |
| `A - "outcome" >> B` | When A ends with `outcome`, run B. |
| `A * B` | A works, B reviews. If B answers `revise`, A works again with B's feedback. |
| `(A * B).limit(n)` | At most `n` rounds (default 5); then the loop ends `exhausted`. |
| `each(A, over="tasks")` | Run A for every task in the artifact `tasks`. |

`A * B * C` is `(A * B) * C`: a loop inside a loop. C reviews only after B has approved, and if C
asks for changes the inner loop starts again, so B judges the new work too. Each loop counts its own
rounds.

Only a unit that can answer `revise` can review: a `Step` (as a reviewer it may answer `revise`), a
`Check`, a `Human`, a `Merge`, or a nested flow that can end with `revise`. A `Pass` or a `Loop`
cannot: `A * B` raises a `FlowError` as soon as it is written.

Expressions are plans. `A >> B` on its own does nothing; it runs only when passed to `Flow(...)`. A chain
used where a unit is expected, such as `(A >> B) * C`, becomes a nested flow.

## Outcomes

An **outcome** is how a unit ended: a status, with feedback, a summary and the artifacts it produced.

| Status | Meaning |
| --- | --- |
| `done` | The work is complete, or a reviewer approved it. |
| `revise` | A reviewer asks for changes; its feedback goes back to the worker. |
| `blocked` | An agent or person cannot continue without outside help. |
| `failed` | Something broke: an exception, a timeout, outputs still invalid after repairs, a command that could not run. |
| `exhausted` | A loop ran out of rounds, or a flow reached a unit more than `max_visits` times (default 10). |
| `incomplete` | `each` finished, but not every task is `done`. |
| any name in `routes` | An agent chose another way to end, such as `"unclear"`. |

A flow follows the edge for the status a unit ended with. **An outcome with no route ends the flow
with that outcome**, so you see what happened rather than a silent stop.

A run can also end with three statuses no unit returns: `budget` (a [budget](guides/budgets.md) was
reached), `usage limit` (the harness account cannot run agents for now) and `stopped`. All three can
be [resumed](guides/resuming.md).

## Artifacts

An **artifact** is a named value that flows between units: a run input (`--input idea=...`), or a file
a step wrote. A step declares the files it must write in `outputs`, by name, and a later step names the
ones it reads in `inputs`.

- **Outputs are verified.** When a step says it is done, every declared output must exist inside the
  workspace and, for a `JsonFile` or `TaskFile`, be valid. Otherwise the agent gets up to `repairs`
  extra turns (default 2) to fix them, and then the step fails.
- **Outputs are snapshots.** Each file is copied into the run's `artifacts/` directory when it is
  verified, so later edits cannot change what was reviewed. A `Human` reviewing the work sees the live
  files, and an approval snapshots them again.
- **Inputs are checked before running.** `Flow` works out which artifacts exist on every route to each
  unit; a step whose input might be missing is a `FlowError` before anything runs.

Inside `each`, the body receives the current task as the input `"task"`.

## Tasks

A **task list** is an artifact produced by a planner: tasks with an `id`, a `goal`, `acceptance`
criteria and `depends_on`. It is a `TaskFile`, in JSON (`tasks.json`) or Markdown (`tasks.md`). A
task list with duplicate ids, an unknown dependency or a cycle is invalid, and goes back to the planner.

`each(body, over="tasks")` runs `body` once per task. A task starts when every task it depends on is
`done`; independent tasks run at the same time, up to `concurrency`. A task whose dependency did not
finish is `blocked` and never starts. With `isolation="worktree"` (the default) every task works in
its own git worktree and branch, and `Merge` brings it into the integration branch one task at a time.
See [Split work into tasks](guides/tasks.md).

## Runs

A **run** has an id (generated, or `--id`), a directory under `~/.mickro-factory/runs/<run-id>`, and a
**journal**: an append-only record of every step that started and ended, every conversation, and
every cost.

- **Isolation.** By default a run works on the branch `factory/<run-id>/main`, in its own worktree.
  Your checkout is never touched. With `--in-place` (`isolate=False`) it works in the directory itself.
- **Replay.** Each step is recorded with the outcome that led to it (its **cause**). Running the same
  run id again replays every recorded outcome instead of repeating the work, and continues from the
  first step that did not finish. Redoing a step invalidates everything after it.
- **Conversations.** A step continues its own conversation across rounds (`session="resume"`), so the
  agent sees the feedback in context. Each review starts a fresh conversation.
- **Shape.** A run can only be continued with the same flow, inputs and workspace; loop limits may
  change between attempts.

See [Resume and recover](guides/resuming.md) and [Files and directories](reference/files.md).

## Harnesses

A **harness** runs one agent turn: it starts the agent's own CLI, sends the prompt, and returns a
**reply** with a status, feedback, a summary, and what the turn cost. Built in are `Claude` (Claude
Code), `Codex` (OpenAI's Codex CLI), `Antigravity` (Google's `agy`) and `OpenCode` (OpenCode's CLI),
plus `Scripted` for tests. Any object with the `Harness` methods works. See
[Harnesses](reference/harnesses.md).

## Sandboxes

A **sandbox** confines each agent turn and each check command: `Host` (no confinement, the default),
`Docker`, `Podman`, `Seatbelt` (macOS) or `Bubblewrap` (Linux). In every sandbox but `Host`, the
repository's history is read-only, each conversation gets a home of its own, and only agents receive
credentials. See [Run agents in a sandbox](guides/sandboxes.md).

## Cost

Every turn counts **tokens**: everything the model read, cached or not, plus what it wrote. Turns also
count **dollars** when the price is known: Claude Code and OpenCode report it, and Codex and
Antigravity turns have one when given `price=`. A `+`, as in `$0.42+`, means some turns used tokens of
an unknown price. See [Budget tokens and dollars](guides/budgets.md).

## In code

| Concept | Python |
| --- | --- |
| Units | `Step`, `Check`, `Human`, `Merge`, `Pass`, `Loop`, `Each`, `Flow` (all `Unit`) |
| Operators | `>>`, `-`, `*` on units; `Loop.limit(n)`; `each(...)`; `Unit.named(name)` |
| Outcome, artifact | `Outcome`, `Artifact` |
| Structured outputs | `JsonFile`, `TaskFile`, `Task`, `MarkdownTasks`, `task_problems` |
| Validation | `Flow.validate(inputs)`, `FlowError` |
| A run | `await Flow.run(...)` → `RunResult` |
| Harnesses | `Claude`, `Codex`, `Antigravity`, `OpenCode`, `Scripted`; `Harness`, `Turn`, `Reply`; `agent` |
| Sandboxes | `Host`, `Docker`, `Podman`, `Seatbelt`, `Bubblewrap`; `Sandbox`, `SandboxError` |
| Windows for people | `DefaultTerminal`, `Ghostty`, `NoTerminal`, `Terminal`, `TerminalError` |
| Prompts | `PromptTemplate` |

The full list is in the [Python API reference](reference/python-api.md).
