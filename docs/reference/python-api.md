# Python API

Everything is imported from `mickro_factory`; these are the names in its `__all__`. Units, harnesses
and sandboxes are frozen dataclasses: build them once and reuse them.

## Units

| Name | Signature |
| --- | --- |
| `Step` | `Step(name, harness, prompt, inputs=(), outputs={}, routes=(), interactive=False, session="resume", repairs=2, timeout=3600, sandbox=None)` |
| `Check` | `Check(name, test, inputs=(), timeout=900, sandbox=None)`; `test` is a shell command or `fn(CheckInputs) -> list` (may be async) |
| `Human` | `Human(name, instructions="")` |
| `Merge` | `Merge(name="merge", verify=None, timeout=900, sandbox=None)` |
| `Pass` | `Pass(name, note="")` |
| `Loop` | `Loop(name, worker, reviewer, max_rounds=5)`; made by `worker * reviewer`, named `"<worker>+<reviewer>"` |
| `Each` | `Each(name, body, over, concurrency=1, isolation="worktree", model=Task)`; made by `each(...)` |
| `each` | `each(body, *, over, concurrency=1, isolation="worktree", model=Task, name=None) -> Each`; `name` defaults to `over` |
| `Flow` | `Flow(*expressions, name="flow", max_visits=10, sandbox=None)` |
| `Unit` | The base class of all of these. |

The options are explained in [Write a recipe](../guides/recipes.md), [Split work into tasks](../guides/tasks.md)
and [Bring people into the loop](../guides/people.md).

Every unit has:

- `>>`, `-` and `*`: see [operators](../concepts.md#operators);
- `named(name)`: a copy with another name;
- `outcomes(reviewing=False)`: the statuses it can end with;
- `walk()` and `children()`: the unit and the units inside it.

`Loop` adds `limit(rounds)`, which returns a copy with another `max_rounds`.

`CheckInputs(workspace, artifacts)` is what a `Check` function receives: the workspace `Path`, and its
`inputs` by name, loaded (text for files, parsed data for JSON, the value for run inputs and tasks).

## Flow

```python
Flow.validate(inputs=()) -> dict[str, Any]
```

Checks wiring and artifacts without running, given the names (or a mapping) of the run inputs. Returns
the declared outputs by name. Raises `FlowError`.

```python
Flow.to_mermaid() -> str
```

The flow as a Mermaid flowchart, as `fac check` prints it.

```python
await Flow.run(inputs=None, *, workspace=".", run_id=None, isolate=True, budget_usd=None,
               budget_tokens=None, sandbox=None, terminal=None, home=None, progress=True,
               permissions="safe") -> RunResult
```

| Argument | Meaning |
| --- | --- |
| `inputs` | Run inputs by name. `None` when resuming reuses the ones the run started with. |
| `workspace` | The repository (or, with `isolate=False`, the directory) to work in. |
| `run_id` | Name of the run; an existing unfinished run is resumed. Default: 8 random hex digits. |
| `isolate` | Work on branch `factory/<run-id>/main` in its own worktree (`True`), or in `workspace` itself. |
| `budget_usd`, `budget_tokens` | Stop starting agent turns past these; see [budgets](../guides/budgets.md). |
| `permissions` | What agents may do without asking: `"safe"`, `"auto"` or `"unsafe"`; see [permissions](../guides/permissions.md). |
| `sandbox` | Default sandbox for every agent and command that sets none; overrides the flow's. |
| `terminal` | Where windows for people open (default: `DefaultTerminal`). |
| `home` | Where runs are stored (default: `$MICKRO_FACTORY_HOME`, else `~/.mickro-factory`). |
| `progress` | Show the progress display on stderr. |

`RunResult` fields:

| Field | Holds |
| --- | --- |
| `run_id` | The run's id. |
| `status` | How the run ended: an [outcome](../concepts.md#outcomes), `budget`, `usage limit` or `stopped`. |
| `feedback` | Why, when it did not end `done`. |
| `artifacts` | Every artifact produced, by name (`Artifact`). |
| `directory` | The run directory. |
| `workspace` | Where the work is: the run's worktree, or the directory itself. |
| `branch` | `factory/<run-id>/main`, or `None` without isolation. |
| `cost_usd` | Dollars of the turns whose price is known. |
| `tokens` | Every token, read and written. |

## Data

| Name | Fields |
| --- | --- |
| `Outcome` | `status`, `feedback=""`, `summary=""`, `artifacts={}`, `session=None`, `id=""` |
| `Artifact` | `kind` (`"value"`, `"file"` or `"json"`), `value`, `path` (the snapshot), `source` (the file in the workspace); `load()` returns the value, the file's text, or its parsed JSON |
| `JsonFile` | `JsonFile(path, type=Any, check=None, parse=None, format=None)`; `read(text) -> (data, problems)`, `problems(text)`, `describe()` |
| `TaskFile` | `TaskFile(path, model=Task) -> JsonFile \| TaskDirectory`; Markdown when `path` ends in `.md`, directory of `task-<id>.md` + generated `tasks.md` when `path` has no `.json` or `.md` extension |
| `Task` | `id`, `title=""`, `goal`, `acceptance`, `depends_on=[]`; a pydantic model that forbids unknown fields; subclass to add fields |
| `MarkdownTasks` | `MarkdownTasks(model=Task)`; calling it with text returns the tasks as dicts, or raises `ValueError` with one problem per line; `describe()` is the format told to the planner |
| `task_problems` | `task_problems(tasks) -> list[str]`: empty list, duplicate ids, unknown dependencies, cycles |
| `PromptTemplate` | `PromptTemplate(text)`; `fill(**values) -> str`, `names` |
| `Prompts` | `Prompts(folder="prompts")`: the `*.md` files of a folder beside the recipe; `prompts.spec_review` or `prompts["spec-review"]` is `spec-review.md`; iterating gives the names; `folder` is the resolved path |

## Harnesses

| Name | Signature |
| --- | --- |
| `Claude` | `Claude(model=None, system_prompt=None, skills=(), plugins=(), hooks=None, permission_mode="acceptEdits", allowed_tools=(), disallowed_tools=(), extra_args=(), executable="claude")` |
| `Codex` | `Codex(model=None, instructions=None, sandbox="workspace-write", config={}, extra_args=(), executable="codex", price=None)` |
| `Antigravity` | `Antigravity(model=None, effort=None, instructions=None, mode="accept-edits", allow=(), settings={}, extra_args=(), executable="agy", price=None)` |
| `OpenCode` | `OpenCode(model=None, agent=None, instructions=None, skills=(), permissions=(), config={}, extra_args=(), standalone=True, executable="opencode")` |
| `Scripted` | `Scripted(function, chat=None)` |
| `agent` | `agent(skill=None, *, harness=None, plugin=None, allowed=(), model=None)`: the same agent for whichever harness; `MF_HARNESS` names it |
| `Harness` | The protocol: `run`, `chat_command`, `start_command` |
| `Turn` | What a harness receives |
| `Reply` | `Reply(status, feedback="", summary="", cost_usd=None, tokens_in=0, tokens_out=0)` |

See [Harnesses](harnesses.md).

## Sandboxes

| Name | Signature |
| --- | --- |
| `Host` | `Host()` |
| `Docker`, `Podman` | `Docker(image, env_file=None, env={}, home=None, read_only=(), network="bridge", memory="4g", cpus=None, extra_args=(), checks_network=None)` |
| `Seatbelt`, `Bubblewrap` | `Seatbelt(env_file=None, env={}, home=None, read_only=(), network=True, writable=(), readable=(), hide=("~",))` |
| `Sandbox` | The protocol: `check`, `wrap`, `stop`, `stop_run` |

See [Sandboxes](sandboxes.md).

## Windows for people

| Name | Is |
| --- | --- |
| `Terminal` | The protocol: `open(command, *, cwd, title)` starts `command` in a new window and returns. |
| `DefaultTerminal` | The process-wide terminal: Ghostty on macOS when installed, else none. `DefaultTerminal.use(terminal)` chooses another; `use(None)` detects again. |
| `Ghostty` | Ghostty on macOS, through AppleScript. `Ghostty.available()`; `open_tab(...)` keeps windows in one. |
| `NoTerminal` | Opens nothing; the command that answers a request is always shown. |

## Errors

| Name | Raised when |
| --- | --- |
| `FlowError` | The flow is wired incorrectly, or a run cannot start or continue as asked. A `ValueError`. |
| `SandboxError` | A sandbox cannot be used as configured. |
| `TerminalError` | A window could not be opened; the request stays pending. |
