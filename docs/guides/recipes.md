# Write a recipe

A recipe is a Python file that defines one `Flow`. `fac run recipe.py` executes the file and runs that
flow; if the file defines several, name one: `fac run recipe.py:review`. A flow used inside another
does not count, so a file with `Build` and `factory = Flow(... Build ...)` runs `factory`.

```python
"""What this factory makes, and the inputs it needs (--input idea=...)."""

from mickro_factory import Check, Claude, Flow, Human, Step

TESTS = "pytest -q"  # settings that depend on the environment, at the top

Spec = Step("spec", Claude(), "Write SPEC.md for the idea.", inputs=["idea"], outputs={"spec": "SPEC.md"})
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Implement SPEC.md.", inputs=["spec"])

factory = Flow(Spec * Human("approve") >> Code * Check("tests", TESTS), name="build")
```

Always check a recipe before running it; checking starts no agents:

```sh
fac check recipe.py --input idea="A todo app"
```

## Agents: Step

```python
Step(
    name,
    harness,
    prompt,
    inputs=(),
    outputs={},
    routes=(),
    interactive=False,
    session="resume",
    repairs=2,
    timeout=3600,
    sandbox=None,
)
```

| Option | Meaning |
| --- | --- |
| `harness` | Who does the work: `Claude(...)`, `Codex(...)`, `Antigravity(...)`, `OpenCode(...)` or `Scripted(...)`. |
| `prompt` | Plain text. Use [`PromptTemplate`](#reusable-prompts) to fill in values, or [`Prompts`](#prompts-in-markdown-files) for files. |
| `inputs` | Names of artifacts the agent receives: run inputs, or outputs of earlier steps. |
| `outputs` | `{name: "FILE"}` or `{name: JsonFile(...)}`: files the agent must write, relative to the workspace. |
| `routes` | Extra outcomes the agent may choose, for `step - "name" >> ...`. |
| `interactive` | A conversation with a person in a terminal window; see [people](people.md#talk-to-an-agent). |
| `session` | `"resume"` continues the same conversation every round; `"fresh"` starts a new one each time. |
| `repairs` | Extra turns to fix missing or invalid outputs before the step fails. |
| `timeout` | Seconds per turn; then the step fails. `None` for no limit. |
| `sandbox` | Where this step's agent runs, overriding the flow's; see [sandboxes](sandboxes.md). |

The agent's prompt is your `prompt`, followed by what the factory adds:

- `## Feedback to address`: a reviewer's or a failed check's feedback, in later rounds. When the
  conversation continues, only the feedback is sent, not your prompt again.
- `## Work under review`: for a reviewer, the worker's summary and the commit to compare with.
- `## Inputs`: each input, inline for a value, or as a path to read for a file.
- `## Files to write, relative to the working directory`: the declared outputs and their formats.
- `## Finish with a status`: the statuses it may end with (`done`, `blocked`, its routes; `revise`
  when it reviews), returned as structured output.
- In a sandbox, a note that git is read-only and changes are committed for it.

## Choose a path: routes

A step can end in more ways than `done`. Name them in `routes` and send each one somewhere with `-`:

```python
Triage = Step("triage", Claude(), "Answer 'done' if you can fix ISSUE.md, or 'unclear'.", routes=["unclear"])
Fix = Step("fix", Claude(), "Fix the issue described in ISSUE.md.")
Ask = Human("clarify", "Add the missing details to ISSUE.md.")

factory = Flow(
    Triage >> Fix,
    Triage - "unclear" >> Ask,
)
```

Each expression passed to `Flow` adds edges; the first one's first unit is where the run starts. Every
unit must be reachable from it. An outcome with no route ends the run with that outcome.

## Judges: Check

```python
Check(name, test, inputs=(), timeout=900, sandbox=None)
```

`test` is a shell command or a Python function.

A **command** runs with `/bin/sh -c` in the workspace. Exit 0 is `done`. Any other exit is `revise`,
with the command and the last 6000 characters of its output as feedback. Exit codes 125, 126 and 127
(the command or its container could not run) are `failed`, because no revision of the work fixes them.
A command that runs past `timeout` seconds is `revise`. Commands run in the sandbox, without the
agents' credentials.

A **function** receives a `CheckInputs` with `workspace` (a `Path`) and `artifacts` (the loaded
`inputs`), and returns a list of problems; an empty list passes. It may be `async`. It runs in the
factory's own process, so it cannot be sandboxed.

```python
from mickro_factory import Check, Claude, Flow, Step


def has_readme(check):
    readme = check.workspace / "README.md"
    if not readme.exists():
        return ["There is no README.md"]
    if "## Usage" not in readme.read_text():
        return ["README.md needs a '## Usage' section"]
    return []


Docs = Step("docs", Claude(), "Document this project in README.md.")

factory = Flow(Docs * Check("readme", has_readme))
```

## Structured outputs: JsonFile

`JsonFile(path, type=Any, check=None, parse=None, format=None)` is an output that must be valid data,
not just exist. `type` is anything pydantic validates (a model, `list[Model]`, `dict[str, int]`);
`check(value)` returns more problems. Problems go back to the agent as a repair turn.

```python
from pydantic import BaseModel

from mickro_factory import Claude, JsonFile, Step


class Estimate(BaseModel):
    hours: float
    risks: list[str]


Estimator = Step(
    "estimate",
    Claude(),
    "Estimate the work in SPEC.md.",
    inputs=["spec"],
    outputs={
        "estimate": JsonFile(
            "estimate.json", Estimate, check=lambda e: [] if e.hours > 0 else ["hours must be positive"]
        )
    },
)
```

A later step's input `estimate` is the parsed JSON. For a format other than JSON, give `parse(text)`,
which returns the data or raises `ValueError` with one problem per line, and `format`, which tells the
agent how to write the file. `TaskFile` is built this way; see [tasks](tasks.md).

## Placeholders: Pass

`Pass(name, note="")` does nothing and is `done`. Use it for a part your environment fills in later;
replace it with a `Step`, a `Check` or a nested `Flow`, and the wiring stays the same.

```python
Deploy = Pass("deploy", "deploy to staging, run smoke tests, then deploy to production")
```

## Nested flows and names

A flow is a unit, so it can be used in another: `Flow(Plan >> Build, name="planning") >> Ship`. A chain
used where a unit is expected, such as `(Code >> Docs) * Review`, becomes a nested flow on its own.

Names must be unique within a flow. To run one definition twice as separate units, give the copy
another name:

```python
Lint = Check("lint", "ruff check .")
factory = Flow(Lint >> Code >> Lint.named("lint-again"))
```

Without `.named`, `Lint >> Code >> Lint` is the same unit twice: a cycle back to the first `lint`.

`Flow(*expressions, name="flow", max_visits=10, sandbox=None)`: `max_visits` ends a flow that reaches
the same unit more than that many times as `exhausted`, so a cycle of routes cannot run forever.
Only the flow being run can set a `sandbox`; set it on steps of nested flows instead.

## Reusable prompts

```python
from mickro_factory import Claude, Flow, PromptTemplate, Step

REVIEW = PromptTemplate("""
    Review the change as a {role}.
    Report at most {limit} problems, the most serious first.
""")

Security = Step("security", Claude(), REVIEW.fill(role="security engineer", limit=5))
Style = Step("style", Claude(), REVIEW.fill(role="maintainer who cares about readability", limit=3))

factory = Flow(Security >> Style)
```

Only `{name}` is a placeholder, so JSON and code can be pasted unchanged; `{{name}}` is a literal
`{name}`. Common indentation and surrounding blank lines are removed. A missing or unknown name is a
`ValueError`.

## Prompts in Markdown files

Long prompts read better as files. Put one Markdown file per prompt in a folder beside the recipe:

```text
factory.py
prompts/
  spec.md
  spec-review.md
```

```python
from mickro_factory import Claude, Flow, Prompts, Step

prompts = Prompts("prompts")

Spec = Step("spec", Claude(), prompts.spec, outputs={"spec": "SPEC.md"})
Review = Step("spec-review", Claude(), prompts.spec_review, inputs=["spec"])

factory = Flow(Spec * Review)
```

`prompts.spec_review` reads `spec-review.md` (`prompts["spec-review"]` works too). A relative folder is
found beside the file that creates `Prompts`, so the recipe and its prompts move together. Every file is
read when the recipe loads: a missing folder or prompt is a `FlowError` then, not halfway through a
run. A prompt file can still use `PromptTemplate(prompts.review).fill(...)` for values.

## Mistakes caught before running

Writing a unit, or `Flow(...)`, raises a `FlowError` for:

- a name that is not letters, digits and `_ . + -`, or two different units with the same name;
- an edge for an outcome its unit never ends with, or two targets for one outcome;
- `A - "outcome"` with nothing after it, or a unit not reachable from the start;
- a reviewer that can never answer `revise`, or both sides of `*` with the same name;
- an output path that is absolute or leaves the workspace, or a prompt that is not a string.

`Flow.validate(inputs)`, which `fac check` and every new run call, also raises it for:

- an input that is not produced on every route to the unit that needs it, including `each`'s `over`;
- an artifact declared with two different files;
- `Merge` outside `each(..., isolation="worktree")`.

## Run from Python

```python
result = await factory.run({"idea": "A todo app"}, workspace="path/to/repo", budget_usd=20)
print(result.status, result.branch)
```

`Flow.run` takes the same options as `fac run`, and a few more: `isolate`, `sandbox`, `terminal`,
`home` and `progress`. See the [Python API](../reference/python-api.md#flow).
