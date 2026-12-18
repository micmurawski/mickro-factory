---
name: mickro-factory
description: Install the mickro-factory CLI (`fac`) and write and check recipes, the Python files that wire AI agents, checks and people into a software factory. Use when someone wants to install mickro-factory or fac, write or change a recipe or factory.py, wire Step, Check, Human, Merge or each into a Flow, or run, resume and watch a factory.
metadata:
  version: 0.3.0
---

# mickro-factory

mickro-factory turns a Python expression into a software factory: agents do the work, checks judge it,
people approve it, and work that isn't good enough goes back. A **recipe** is a Python file that defines
one `Flow`; `fac` runs it.

This skill matches mickro-factory 0.3.0 (see `version` above). If `fac --version` reports another
version, run `fac skill install` to get the skill that matches it.

## Install the CLI

Needs Python 3.11+, git, macOS or Linux, and Claude Code (`claude`) for `Claude` agents.

```sh
pipx install mickro-factory            # recommended: `fac` on PATH, isolated
pip install mickro-factory             # or into the current environment
pipx install 'mickro-factory[tui]'     # with the `fac top` viewer
pipx install -e /path/to/clone         # from a checkout, editable
fac --version
```

Before the first run, trust the factory's folder once, so agents never stop at Claude's trust prompt:
`mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude`, choose "Yes", then `/exit`.

Agents run on the host with the host's `claude` login by default. Docker needs a token
(`claude setup-token`) in an env file: `Docker("mickro-factory", env_file="~/.config/factory.env")`.

## Write a recipe

Start from this skeleton and change it.

```python
"""What this factory makes, and the inputs it needs (--input idea=...)."""

from mickro_factory import Check, Claude, Flow, Human, Merge, Step, TaskFile, each

TESTS = "pytest -q"  # environment-specific settings at the top

Plan = Step(
    "plan",
    Claude(),
    "Split the idea into small tasks with testable acceptance criteria.",
    inputs=["idea"],
    outputs={"tasks": TaskFile("tasks.md")},
)
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Implement the task, test first.", inputs=["task"])
Review = Step("review", Claude(), "Review the change strictly against the task.", inputs=["task"])
Build = (Code * Check("tests", TESTS) * Review).limit(5)
Tasks = each(Build * Merge(verify=TESTS), over="tasks", concurrency=3)

factory = Flow(
    Plan * Human("approve-plan") >> Tasks,
    Tasks - "incomplete" >> Human("help"),
    name="build",
)
```

### Building blocks

| Write | Meaning |
| --- | --- |
| `Step(name, harness, prompt, inputs=[...], outputs={...})` | an agent does a job |
| `Check(name, "command")` or `Check(name, fn)` | judges the work; `fn(check)` returns a list of problems, empty means pass |
| `Human(name, "instructions")` | a person approves, asks for changes or stops |
| `A >> B` | when A is done, do B |
| `A * B` | A works, B reviews; repeat until B is done (`.limit(n)` rounds, default 5) |
| `A - "outcome" >> B` | when A ends with another outcome, do B |
| `each(body, over="tasks", concurrency=n)` | body runs for every task, each in its own git worktree, in dependency order |
| `Merge(verify="cmd")` | used as the reviewer of a task: merge it into the result, one at a time |
| `Pass(name, "note")` | a placeholder that is done at once, for parts that depend on the environment |
| `Flow(*expressions, name=)` | the whole factory, validated before anything runs |

### Rules that catch most mistakes

- **Names are unique** within a flow. To use one definition twice, `.named("other")` it.
- **Files pass between steps as artifacts.** `outputs={"spec": "SPEC.md"}` names a file a step must
  write; a later step reads it with `inputs=["spec"]`. Run inputs (`--input idea=...`) are artifacts too.
  Inside `each`, the body gets the task as the input `"task"`.
- **Task lists** come from `TaskFile("tasks.md")` (Markdown, easy to review) or `TaskFile("tasks.json")`.
  Each task has `id`, `goal`, `acceptance`, `depends_on`. Add fields by subclassing `Task` and passing
  `model=` to both `TaskFile(...)` and `each(...)`.
- **Outcomes.** Every unit can end `done`. Reviewers can also answer `revise`. Agents can answer
  `blocked`, or any name listed in `routes=[...]`. `each` ends `incomplete` when a task fails. An outcome
  with no `-` route ends the run with that outcome.
- **Permissions.** `Claude()` may edit files; every command it may run goes in `allowed_tools`, such as
  `["Bash(pytest *)"]`. Skills: `Claude(plugins=["path/to/plugin"], skills=["plugin:skill"],
  allowed_tools=["Skill"])`.
- **Expressions do nothing on their own.** Only what is passed to `Flow(...)` runs. Define exactly one
  flow per file, or run a specific one with `fac run recipe.py:name`.
- **Prompts are plain strings.** Keep long ones as Markdown files in a `prompts/` folder beside the
  recipe: `prompts = Prompts("prompts")`, then `prompts.spec_review` is `prompts/spec-review.md`.
  Use `PromptTemplate("... {name} ...").fill(name=...)` for one prompt with variations.
- **Interactive steps** (`interactive=True`) are a conversation with a person in a terminal window.

## Check before you run

Always check a recipe before running it; checking is free and starts no agents:

```sh
fac check recipe.py --input idea="..."   # validates wiring, inputs and artifacts; prints the graph
```

To try the wiring without agents or cost, replace harnesses with `Scripted(fn)`, where `fn(turn)` edits
files in `turn.cwd` and returns `Reply("done", summary="...")`, and run
`asyncio.run(factory.run(isolate=False))` in a scratch folder.

## Run it

```sh
fac run recipe.py --id shop --budget 20 --input idea="A shop for second-hand books"
fac list runs                    # what ran, and how it ended
fac top --id shop                # browse tasks and progress (needs the [tui] extra)
fac watch --id shop code         # follow one agent
fac inbox / fac review           # what waits for a person, and answer it
fac resume                       # continue a stopped run
```

Work happens on the branch `factory/<run-id>/main`; the checkout is never touched. Runs, prompts and
agent output are kept in `~/.mickro-factory/runs/<run-id>`.
