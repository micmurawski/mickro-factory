# The SDLC recipe

The [SDLC starter](../../src/mickro_factory/starters/sdlc) is a ready-made recipe from an interview to reviewed, merged,
documented code, built from proven prompts. You approve at each stage. It ships with mickro-factory;
`fac new` copies it into your project to run and change:

```sh
fac new factory      # ./factory: factory.py, prompts/, plugin/, README.md
fac run factory/factory.py --id shop --budget 30
```

With the [mickro-factory skill](skills.md) installed, Claude Code starts from this starter when you ask
it to set up a factory, and adapts it to your project.

Run it in the repository you want to change. It calls Claude many times; set a budget.

| File | What it holds |
| --- | --- |
| [`factory.py`](../../src/mickro_factory/starters/sdlc/factory.py) | the steps and the line, in about 85 lines |
| [`prompts/`](../../src/mickro_factory/starters/sdlc/prompts) | one Markdown prompt per step, such as `spec-review.md` |
| [`plugin/`](../../src/mickro_factory/starters/sdlc/plugin) | the skills its agents use |
| [`README.md`](../../src/mickro_factory/starters/sdlc/README.md) | why each stage exists, and credits |

## Stages

| Stage | What happens | You | Writes |
| --- | --- | --- | --- |
| interview | An agent interviews you, using the `grilling` skill, until no decision is open. | answer in a window | `REQUIREMENTS.md` |
| spec | A spec, read by a fresh reviewer (up to 3 rounds). | answer open questions, approve | `SPEC.md` |
| plan | Tasks as vertical slices, with the `codebase-design` skill, checked by an analyst (up to 3 rounds). | approve | `tasks/` (`tasks.md`, `task-*.md`) |
| tasks | Each task: code test first, every check, a review, merge; in its own worktree. | help if tasks don't finish | |
| hardening | The whole change: every check, a verification, then a review of the whole branch (up to 3 rounds). | | |
| pull request | A pull request description and changelog entry. | approve to merge | `PR.md`, `CHANGELOG.md` |
| release | A release plan with a rollout and rollback. | fill in the TODOs, approve | `RELEASE.md` |
| deploy, monitor | Placeholders (`Pass`) for your environment. | | |

```text
interview >> spec * review * approve >> plan * review * approve >> each task
  >> hardening >> pull request * approve >> release plan * approve >> deploy >> monitor
```

If some tasks can't be finished, `help` asks you what to do. To try them again once you have fixed
the cause, block `help`, then `fac retry tasks` and `fac resume`: finished tasks are kept
([resuming](resuming.md#run-a-step-again)).

## Adapt it

Run `fac new` (or copy the folder) and change the section marked `Your environment` at the top of
`factory.py`:

```python
TESTS = "pytest -q"
LINT = "ruff check ."
COMMANDS = ["Bash(pytest *)", "Bash(ruff *)"]  # what builders may run, besides reading and editing
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode
```

- `Tests` and `Lint` judge every task and the whole change again; together they are the `verify`
  command of each merge.
- `COMMANDS` are the commands builders may run. Reviewers only read.
- `HARNESS` says which tool runs the agents: Claude Code, Codex, Antigravity or OpenCode. The
  `MF_HARNESS` environment variable says it too, so you can change it without touching the recipe.
- Each task runs with `concurrency=3`; change it in `Built`.

To change what an agent is told, edit its file in `prompts/`; the recipe reads them with
[`Prompts`](recipes.md#prompts-in-markdown-files) when it loads, so a missing prompt is an error before
anything runs.

Deployment and monitoring depend on where you run, so they are placeholders:

```python
Deploy = Pass("deploy", "deploy to staging, run smoke tests, then deploy to production behind a flag")
```

Replace a `Pass` with a `Step`, a `Check` or a nested `Flow`, and the rest of the factory stays the same.

## Tasks with interfaces

The planner writes `tasks/task-<id>.md` files (and mickro-factory generates the topologically
sorted `tasks/tasks.md` index) with `SliceTask`, a [task model](tasks.md#your-own-task-fields) that
adds `interfaces`: what a task provides to others and uses from them, with exact names and signatures,
so tasks built at the same time fit together. A plan reviewer checks that every requirement has a task,
that tasks are small and testable, and that dependencies and interfaces agree.

## Skills

Its agents use skills by Matt Pocock (`grilling`, `tdd`, `codebase-design`, `diagnosing-bugs`,
`code-review`, `pr`), Jesse Vincent (`verification-before-completion`) and Addy Osmani
(`shipping-and-launch`). They come with the example as a plugin in
[`plugin/`](../../src/mickro_factory/starters/sdlc/plugin), which each agent loads, so you install nothing.
[`SOURCES.md`](../../src/mickro_factory/starters/sdlc/plugin/SOURCES.md) lists their exact sources and licences.

Each agent gets one skill, the one its job needs, and may not use the others: the planner designs,
the builder writes tests first, the hardener debugs, the reviewers review. An agent told about four
skills uses none of them well.

With Docker, also mount the plugin: `Docker(..., read_only=[PLUGIN])`. OpenCode reads the skills from
the same directory, so it needs the plugin there as well.

## Another harness

The starter does not insist on Claude Code. `HARNESS` at the top of `factory.py` says which tool runs
the agents: `claude`, `codex`, `antigravity` or `opencode`. Claude Code and OpenCode read the skill
from the plugin; the other harnesses get the skill's text in the agent's prompt, and the commands it
may run as the permissions their tool understands. See [other agents](other-agents.md#one-agent-whichever-harness).
