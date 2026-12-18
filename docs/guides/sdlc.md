# The SDLC recipe

[`examples/sdlc.py`](../../examples/sdlc.py) is a ready-made recipe from an idea to reviewed, merged,
documented code, built from proven prompts. You approve at each stage.

```sh
fac run examples/sdlc.py --id shop --budget 30 --input idea="A shop for second-hand books"
```

Run it in the repository you want to change. It calls Claude many times; set a budget.

## Stages

| Stage | What happens | You | Writes |
| --- | --- | --- | --- |
| interview | An agent interviews you, using the `grilling` skill, until no decision is open. | answer in a window | `REQUIREMENTS.md` |
| spec | A spec, read by a fresh reviewer (up to 3 rounds). | answer open questions, approve | `SPEC.md` |
| plan | Tasks as vertical slices, checked by an analyst (up to 3 rounds). | approve | `tasks.md` |
| tasks | Each task: code test first, every check, a review, merge; in its own worktree. | help if tasks don't finish | |
| hardening | The whole change: every check, then a review of the whole branch (up to 3 rounds). | | |
| pull request | A pull request description and changelog entry. | approve to merge | `PR.md`, `CHANGELOG.md` |
| release | A release plan with a rollout and rollback. | fill in the TODOs, approve | `RELEASE.md` |
| deploy, monitor | Placeholders (`Pass`) for your environment. | | |

```text
interview >> spec * review * approve >> plan * review * approve >> each task
  >> hardening >> pull request * approve >> release plan * approve >> deploy >> monitor
```

If some tasks can't be finished, `help` asks you what to do.

## Adapt it

Copy the file into your project and change the section marked `ENVIRONMENT` at the top:

```python
CHECKS = {
    "tests": "pytest -q",
    "lint": "ruff check .",
}
TOOLS = ["Bash(pytest *)", "Bash(ruff *)", "Bash(git diff *)", "Bash(git log *)", "Bash(git status *)"]
CONCURRENCY = 3
```

- `CHECKS` judge every task, in order, and the whole change again; together they are the `verify`
  command of each merge.
- `TOOLS` are the commands builders may run. Reviewers get read-only tools.
- `CONCURRENCY` is how many tasks run at once.

Deployment and monitoring depend on where you run, so they are placeholders:

```python
Deploy = Pass("deploy", "deploy to staging, run smoke tests, then deploy to production behind a flag")
```

Replace a `Pass` with a `Step`, a `Check` or a nested `Flow`, and the rest of the factory stays the same.

## Tasks with interfaces

The planner writes `tasks.md` with `SliceTask`, a [task model](tasks.md#your-own-task-fields) that adds
`interfaces`: what a task provides to others and uses from them, with exact names and signatures, so
tasks built at the same time fit together. A plan reviewer checks that every requirement has a task,
that tasks are small and testable, and that dependencies and interfaces agree.

## Skills

Its agents use skills by Matt Pocock (`grilling`, `tdd`, `codebase-design`, `diagnosing-bugs`,
`code-review`, `pr`), Jesse Vincent (`verification-before-completion`) and Addy Osmani
(`shipping-and-launch`). They come with the example as a plugin in
[`examples/sdlc_plugin`](../../examples/sdlc_plugin), which each agent loads, so you install nothing.
[`SOURCES.md`](../../examples/sdlc_plugin/SOURCES.md) lists their exact sources and licences.

With Docker, also mount the plugin: `Docker(..., read_only=[sdlc.PLUGIN])`.
