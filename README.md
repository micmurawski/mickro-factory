# mickro-factory

A small Python DSL for orchestrating agent harnesses, checks and people. Each step is a whole agent
run with its own harness, session and files.

```sh
pip install mickro-factory
```

It needs Python 3.11 or later on macOS or Linux, git, and [Claude Code](https://claude.com/claude-code)
for the `Claude` harness. This is an early version, so the API may still change.

```python
from mickro_factory import Check, Claude, Flow, Human, Merge, Step, TaskFile, each

Gather = Step(
    "gather",
    Claude(skills=["interview"]),
    "Interview me about the project.",
    outputs={"requirements": "requirements.md"},
    interactive=True,
)
Plan = Step(
    "plan",
    Claude(),
    "Split the requirements into tasks.",
    inputs=["requirements"],
    outputs={"tasks": TaskFile("tasks.json")},
)
Execute = Step("execute", Claude(allowed_tools=["Bash(pytest *)"]), "Implement the task.", inputs=["task"])
Review = Step("review", Claude(), "Review the change strictly.", inputs=["task"])

Build = (Execute * Check("tests", "pytest -q") * Review).limit(5).named("build")
Tasks = each(Build * Merge(verify="pytest -q"), over="tasks", concurrency=4)

factory = Flow(
    Gather * Human("approve") >> Plan * Human("approve-plan") >> Tasks >> Check("final", "pytest -q"),
    Tasks - "incomplete" >> Human("escalate"),
)

# Inside an async function:
result = await factory.run(workspace="path/to/repo", budget_usd=20)
print(result.status, result.branch)
```

## Try it

```sh
git clone https://github.com/micmurawski/mickro-factory && cd mickro-factory
python -m pip install -e '.[dev]'
python examples/software_factory.py           # offline, approvals answered automatically
python examples/software_factory.py --human   # offline, you approve in a terminal window
python -m pytest
```

## The `fac` command

```sh
fac run factory.py --id shop --workspace path/to/repo --budget 20
fac list runs
fac list agents --id shop
fac watch --id shop subtract          # follow one agent live, or look back at it
fac watch --id shop subtract/review   # only one stage of it
fac watch --id shop --all             # a Ghostty tab for each agent as it starts
fac inbox                             # what is waiting for you
fac review --id shop                  # answer it
```

- Without `--id`, `run` generates one, and `list agents` and `watch` use the latest run.
- Running an id again continues that run if it did not finish. A finished id cannot be reused.
- `factory.py` is executed. It must define one flow, or name it: `factory.py:build`. Pass flow inputs
  with `--input idea="A calculator"`, and choose a sandbox in the file: `Flow(..., sandbox=box)`.
- `watch` is read-only, and closing it does not affect the agent. It shows messages, tool calls and
  results, shortened. Interactive steps are not recorded, since you are in that conversation.
- Runs started from Python with `flow.run()` can be listed and watched the same way.

`mickro-factory` is the same command under its long name.

## Operators

| Syntax | Meaning |
| --- | --- |
| `A >> B` | when A is `done`, run B |
| `A - "blocked" >> B` | follow another outcome |
| `A * B` | A works, B judges; repeat until B is `done` |
| `each(A, over="tasks")` | run A per task, respecting `depends_on` |

- Expressions are values. Nothing is wired until you pass them to `Flow(...)`; a bare `A >> B`
  line does nothing.
- `*` binds tighter than `-`, which binds tighter than `>>`, so `A * B - "exhausted" >> C`
  needs no parentheses.
- An outcome without a route ends the flow with that status.
- Use `.named("other")` to use one definition twice in a flow.

`Flow` rejects bad wiring when you build it. `run()` also checks that every declared input is
produced on every route leading to it. `flow.to_mermaid()` draws the graph.

## Prompt templates

```python
REVIEW = PromptTemplate("""
    Review the change as a {role}. Report at most {limit} problems.
""")
Security = Step("security", Claude(), REVIEW.fill(role="security engineer", limit=5))
```

`fill()` returns a plain string, and raises an error for a missing or unknown name. Only `{name}` is a
placeholder, so JSON can be pasted as it is; write `{{name}}` for a literal `{name}`. Templates are
filled when you define the flow. Results of earlier steps are added to the prompt through `inputs=`.

## How `A * B` works

- Only B can approve. `revise` sends its feedback to A, and running out of rounds is
  `exhausted`, never `done`. The default is 5 rounds.
- `A * B * C` nests: when C rejects, A and B run again. `.limit(n)` applies to the outer loop only.
- A keeps its conversation between rounds. B starts a fresh one each time.

## Tasks

`TaskFile` requires unique ids, known dependencies and no cycles. An invalid plan goes back to
the planner with the exact problems. Subclass `Task` to add fields: `TaskFile(path, MyTask)` and
`each(..., model=MyTask)`.

Each task gets its own git worktree, created when its dependencies are done. `Merge` integrates
one task at a time. With `Build * Merge()`, conflicts go back to the agent to resolve. If a task
does not finish, its dependents are blocked, other tasks continue, and `each` ends `incomplete`.

Your checkout is never touched: results are on branch `factory/<run-id>/main`. Uncommitted changes
are not included. Worktrees and branches are kept; remove them with `git worktree remove` and
`git branch -D`. In a plain directory, use `run(isolate=False)` with `each(isolation="shared")`.

## People

`Human` opens a window where you can read files and the diff, chat in the agent's own session,
then approve, request changes or block. Changes you make while chatting are what gets approved.
Closing the window leaves the review pending.

An `interactive=True` step opens the conversation directly. Typing `/exit` accepts the result if the
declared outputs were written; otherwise a menu lets you continue the chat or decide.

Claude asks whether you trust a folder the first time it opens there. Runs live under
`~/.mickro-factory`, and trusting that folder covers everything below it, so answer once:

```sh
mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude   # choose "Yes", then /exit
```

That includes the worktree of every repository you run the factory on, whose own Claude settings and
hooks then load without asking. In Docker, `docker/home` already trusts the container's files.

One window is open at a time; for the rest:

```sh
fac inbox
fac review [--id RUN] [AGENT]
```

`DefaultTerminal` decides where windows open. It finds Ghostty on macOS, and otherwise only
prints the command to run. To use another terminal, provide one method:

```python
class MyTerminal:
    def open(self, command, *, cwd, title): ...  # raise TerminalError if it fails


DefaultTerminal.use(MyTerminal())
```

## Docker sandbox

The image is defined in this repository, in [`docker/`](https://github.com/micmurawski/mickro-factory/tree/main/docker):

```sh
docker build -t mickro-factory docker        # edit docker/Dockerfile to add your project's tools
claude setup-token                           # prints a long-lived token
```

Put the token in a private file outside the repository, as `CLAUDE_CODE_OAUTH_TOKEN=...` (or use
`ANTHROPIC_API_KEY=...`), then:

```python
box = Docker("mickro-factory", env_file="~/.config/factory.env", home="docker/home")
await factory.run(workspace="path/to/repo", sandbox=box)
```

Every agent turn, shell `Check` and `Merge(verify=...)` then runs in its own short-lived container.
Set `sandbox=` on a step to override it, or `sandbox=Host()` to opt out.

- A container sees the workspace, this run's artifacts, and the repository's `.git` read-only. Your
  home directory, keychain and other projects are not mounted.
- Only agents get `env_file`. Tests, which run agent-written code, do not.
- Each conversation has its own home directory, so one agent cannot change another's settings.
  `home=` is copied into it: put the skills and settings the agent needs there, since your own
  `~/.claude` is not visible. Use `read_only=[...]` for plugin directories.
- Review chats run in the container too.
- Python functions (`Check("x", function)`, `Scripted`) run on your machine.

What it does not stop:

- **Network access is open by default**, so an agent could send out the code, the repository history
  and its own token. `network="none"` suits checks; agents need their API. To restrict agents, pass
  a Docker network that only reaches a filtering proxy.
- Agents can read `.git/config`. Do not keep credentials in remote URLs.
- The merged result is still agent-written code. Review it before running it on your machine.

With or without Docker, the factory's own git commands skip repository hooks and refuse nested
repositories, because both can run agent-written programs on your machine. Use a `Check` for
linters you normally run as hooks.

## Progress

`run()` shows a live view on stderr: each step and task, its stage, round and limit, time, and cost
against the budget. Finished steps and requested changes stay above it as a log. When the output is
not a terminal (CI, a pipe) only the log is printed. `run(progress=False)` prints nothing except
requests that wait for a person.

In nested loops the round shown is that of the loop currently repeating. When a long task list does
not fit, tasks that failed, are running or need you are shown first and the others are counted.

## Stopping and resuming

```sh
fac resume                # the latest unfinished run, with the options it was started with
fac resume --id shop
```

From Python, call `run()` again with the same `run_id`. It does not matter how the run stopped:
Ctrl-C, a closed window, `kill`, a crash or a reboot.

- **Nothing keeps running.** Every agent and check is tied to the factory by a small guard process,
  which kills it (and its container) as soon as the factory is gone. Resuming waits for that.
- **Finished steps are not repeated.** They are replayed from a journal that is saved as they end.
- **Interrupted agents continue their own conversation** in the same worktree, including half-finished
  edits. They are told to check the state first.
- **Steps that failed or were blocked run again.** Dependents follow once their tasks are done, and
  tasks that already merged stay merged.
- **Answers are kept**, including those you gave while nothing was running.
- **A merge that was cut off** is undone, with a copy in `git stash`, and done again.

Network and service errors are retried three times, after 10, 60 and 180 seconds. When your Claude
usage limit is reached the run ends as `usage limit` and says when it resets; resume it then.

You may change prompts, limits and the budget before resuming, but not the graph, inputs or workspace.

An agent may have done something outside the workspace just before a crash, such as opening a pull
request, and not know it. Steps with such effects should check before repeating them.

Everything is in `~/.mickro-factory/runs/<run-id>` (or `$MICKRO_FACTORY_HOME`). It includes prompts and
tool output, which can contain private data; only your user can read it.

## Limits to know about

- `budget_usd` is checked before each agent turn, so running turns can overshoot it. Interactive
  sessions are not counted.
- `Claude` defaults to `acceptEdits`. Commands the agent needs must be in `allowed_tools`.
- Without `sandbox=`, worktrees separate files but do not restrict what agents can do.
- `Claude` and the offline `Scripted` are the only harnesses. Others implement `Harness`.

## License

[MIT](https://github.com/micmurawski/mickro-factory/blob/main/LICENSE)
