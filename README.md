# mickro-factory

**Build a repeatable software workflow with AI agents, checks, and human review.**

Describe the workflow in Python. `fac` runs it in a Git worktree, sends failed checks back to the
agent, records progress, and lets you resume after interruption. You decide which harnesses and
commands the agents may use, and where a person must approve the work.

```text
idea → agent work → checks and review → approval → merged result
          ↑                 │
          └── feedback ─────┘
```

## Get started

Requires Python 3.11+, Git, and macOS or Linux.

```sh
pipx install mickro-factory
fac skill install          # optional: teach a coding agent to write recipes
```

Start with the included SDLC recipe in the repository you want to improve:

```sh
fac new factory
fac check factory/factory.py
fac run factory/factory.py --id first-run --budget 20
```

`fac new` copies the recipe into `factory/` so you can edit its prompts and settings. The run
works in its own worktree and branch; inspect the result with `git diff` when it finishes.
The budget limits spending on agent turns.

## A small recipe

```python
from mickro_factory import Check, Claude, Flow, Step

Code = Step(
    "code",
    Claude(allowed_tools=["Bash(pytest *)"]),
    "Implement the requested change and make the tests pass.",
)

factory = Flow(Code * Check("tests", "pytest -q"))
```

`*` connects work to review. When the test command fails, its output goes back to the agent; the
loop ends when the check passes or reaches its round limit. `fac check recipe.py` validates the
flow without starting an agent.

## Pick a direction

| Goal | Start here |
| --- | --- |
| Learn the concepts | [Concepts](docs/concepts.md) · [First factory](docs/start/first-factory.md) |
| Set up an end-to-end software workflow | [SDLC recipe](docs/guides/sdlc.md) |
| Research a question and produce a cited report | [Research recipe](docs/guides/research.md) |
| Improve a measurable solution within a budget | [Venture recipe](docs/guides/venture.md) |
| Write a custom workflow | [Recipe guide](docs/guides/recipes.md) |
| Look up a command or public API | [Documentation index](docs/index.md) |

## Watch and continue a run

```sh
fac list runs                  # recent runs and their status
fac watch --id first-run       # follow progress
fac inbox                      # reviews waiting for you
fac review --id first-run      # approve, block, or request changes
fac resume                     # continue a stopped run
```

## Agents and permissions

Recipes can use Claude Code, Codex, Antigravity, or OpenCode. A **harness** starts one of those
tools for a turn. A **sandbox** controls the files and network available to that turn. The default
`Host()` runs with your account’s normal permissions. Docker, Podman, Seatbelt, and Bubblewrap
provide stronger boundaries. See [harnesses](docs/concepts/harnesses-and-sandboxes.md) and
[permission settings](docs/guides/permissions.md).

## Documentation

The [documentation index](docs/index.md) links to the tutorial, guides, concept explanations, and
API reference. The [concept pages](docs/concepts.md) explain how flows, artifacts, runs, harnesses,
and budgets fit together.

## License

MIT. See [LICENSE](LICENSE).
