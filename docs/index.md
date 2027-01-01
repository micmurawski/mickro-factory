# mickro-factory

`mickro-factory` builds a software factory out of AI agents, in a few lines of Python. A **recipe** is
a Python file that wires agents, checks and people into one `Flow`; the `fac` command runs it, keeps
every run on its own git branch, and lets you watch, answer and resume it.

```text
idea ─▶ agents do the work ─▶ checks and reviewers judge it ─▶ you approve ─▶ merged code
              ▲                          │
              └──── revise, with feedback ┘
```

- **Steps** are agent turns in a harness: Claude Code, Codex, Antigravity or OpenCode.
- **Checks** are commands or Python functions that pass or send the work back.
- **People** approve, ask for changes, or talk to an agent in a terminal window.
- **Tasks** from a planner run in parallel, each in its own git worktree, and are merged one at a time.
- **Runs** are journaled, so a stopped run continues where it stopped.

```python
from mickro_factory import Check, Claude, Flow, Merge, Step, TaskFile, each

Plan = Step("plan", Claude(), "Split GOAL.md into small tasks.", outputs={"tasks": TaskFile("tasks.md")})
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Do the task.", inputs=["task"])

factory = Flow(Plan >> each(Code * Check("tests", "pytest -q") * Merge(), over="tasks", concurrency=3))
```

"Plan, then for each task: code until the tests pass, then merge."

Start with [installation](start/installation.md) and [your first factory](start/first-factory.md).
The [concepts](concepts.md) page defines every concept and links to longer explanations.

## Contents

**Start**

- [Install](start/installation.md)
- [Your first factory](start/first-factory.md)

**Concepts**

- [Flows and control flow](concepts/flows.md)
- [Agent work and review](concepts/steps-and-reviews.md)
- [Artifacts and tasks](concepts/artifacts-and-tasks.md)
- [Runs and recovery](concepts/runs-and-recovery.md)
- [Harnesses and sandboxes](concepts/harnesses-and-sandboxes.md)
- [Costs and budgets](concepts/costs-and-budgets.md)

**Guides**

- [Write a recipe](guides/recipes.md)
- [Split work into tasks](guides/tasks.md)
- [Bring people into the loop](guides/people.md)
- [Watch a run](guides/watching.md)
- [Budget tokens and dollars](guides/budgets.md)
- [Resume and recover](guides/resuming.md)
- [Choose what agents may do without asking](guides/permissions.md)
- [Run agents in a sandbox](guides/sandboxes.md)
- [Use Codex, Antigravity and OpenCode](guides/other-agents.md)
- [Give agents skills](guides/skills.md)
- [The SDLC recipe](guides/sdlc.md)
- [The research recipe](guides/research.md)
- [The venture recipe](guides/venture.md)
- [Test recipes without agents](guides/testing.md)

**Reference**

- [CLI](reference/cli.md)
- [Python API](reference/python-api.md)
- [Harnesses](reference/harnesses.md)
- [Sandboxes](reference/sandboxes.md)
- [Files and directories](reference/files.md)

**More**

- [Examples](examples/index.md)
- [Contributing](development/index.md), [releases](development/releases.md) and
  [these docs](development/documentation.md)
- Ideas, not implemented: [what the venture recipe could become](development/ideas/venture.md)
