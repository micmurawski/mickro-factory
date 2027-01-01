# Contributing

```sh
python -m pip install -e '.[dev,tui]'
ruff check . && ruff format --check .     # lint and formatting, line length 120
python -m pytest -q -rs                    # tests/ ; -rs lists what was skipped and why
```

Tests make no model calls: `Scripted` harnesses stand in for agents, a stand-in terminal answers
requests for a person, and runs use real git in temporary repositories. Some tests need tools that may
be missing, and are skipped without them:

| Tests | Need |
| --- | --- |
| Docker sandbox (`tests/test_sandbox.py`) | Docker and the image: `docker build -t mickro-factory docker` |
| Podman, Seatbelt, Bubblewrap (`tests/test_backends.py`) | Podman, macOS, or `bwrap` |
| `fac top` (`tests/test_top.py`) | Textual, from the `tui` extra |

CI ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)) runs the same lint and tests on
Ubuntu and macOS with Python 3.11 and 3.14, and builds the Docker image on one Linux job so the
container tests run there.

## Where things are defined

- [Concepts](../concepts.md) defines every concept (units, operators, outcomes, artifacts, runs) and is
  updated together with the code.
- The [mickro-factory skill](../../src/mickro_factory/skill/SKILL.md) teaches Claude Code to write
  recipes. Update it when the building blocks change, and keep its version equal to the package's; see
  [releases](releases.md#the-skill-is-versioned-with-the-library).

## Layout

| Module | Holds |
| --- | --- |
| `mickro_factory.dsl` | `Unit`, the operators, `Loop`, `Each`, `each`, `Flow`, `RunResult` |
| `mickro_factory.steps` | `Step`, `Check`, `Human`, `Merge`, `Pass`, `JsonFile`, `TaskFile` |
| `mickro_factory.engine` | The state of one run, and the scope each unit sees |
| `mickro_factory.journal` | The append-only run history, and replay |
| `mickro_factory.harness` | `Turn`, `Reply`, the `Harness` protocol, `Claude`, `Scripted` |
| `mickro_factory.codex`, `mickro_factory.antigravity`, `mickro_factory.opencode` | The `Codex`, `Antigravity` and `OpenCode` harnesses |
| `mickro_factory.agents` | `agent`, the same agent for whichever harness |
| `mickro_factory.sandbox` | `Host`, `Docker`, `Podman`, `Seatbelt`, `Bubblewrap`, and the `Launcher` |
| `mickro_factory.confine`, `mickro_factory.guard` | Helpers run as separate processes: the environment and HTTPS proxy of local sandboxes, and the guard that stops a run's processes with it |
| `mickro_factory.process`, `mickro_factory.git` | Child processes, and the git operations for worktrees and merges |
| `mickro_factory.tasks` | `Task`, `task_problems`, `MarkdownTasks` |
| `mickro_factory.review`, `mickro_factory.terminal` | Requests for a person, and the windows they open in |
| `mickro_factory.progress`, `status`, `activity` | The progress display, and the files other terminals read |
| `mickro_factory.watch`, `mickro_factory.top` | `fac list`, `fac watch`, `fac top` |
| `mickro_factory.cli`, `recipe`, `skill` | The `fac` command, loading recipes, and the packaged skill |
| `mickro_factory.prompts`, `models` | `PromptTemplate`; `Outcome`, `Artifact` and the run-level exceptions |
