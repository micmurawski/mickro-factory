"""One pull request per task: opened, discussed, corrected and merged on GitHub. See README.md.

fac run factory/factory.py --id shop --budget 20
"""

import os

from pull_requests import PROPOSAL, PROPOSE, land

from mickro_factory import Check, Flow, Human, Pass, Step, TaskFile, agent, each

# Your environment (more settings are at the top of pull_requests.py) ---------------------
TESTS = "pytest -q"
COMMANDS = ["Bash(pytest *)"]  # what the coding agent may run, besides reading and editing
READS = ["Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git status *)"]
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode

Release = Pass("release", "tag a version and publish it, now that every pull request is merged")


def worker(skill: str | None = None, *, runs: list[str] = READS):
    """An agent of the chosen harness. It may read the workspace, and run what it is allowed to."""
    return agent(skill, harness=HARNESS, allowed=runs)


# The steps -------------------------------------------------------------------------------
Plan = Step(
    "plan",
    worker(),
    "Ask me what to build, one question at a time, and read the code it touches. Then split it into small tasks, "
    "each a pull request that can be reviewed and merged on its own, with testable acceptance criteria. "
    "A task that needs another one's code depends on it.",
    outputs={"tasks": TaskFile("tasks.md")},
    interactive=True,
)
Code = Step(
    "code",
    worker(runs=COMMANDS),
    f"Implement the task, test first.\n\n{PROPOSE}",
    inputs=["task"],
    outputs={"proposal": PROPOSAL},
)

# The line --------------------------------------------------------------------------------
Tasks = each(land((Code * Check("tests", TESTS)).limit(5), "task"), over="tasks", concurrency=3)

factory = Flow(
    Plan * Human("approve-plan", "Is this the right split into pull requests?") >> Tasks >> Release,
    Tasks - "incomplete" >> Human("help", "Some pull requests did not land. Fix the cause, block, fac retry, resume."),
    name="pull-requests",
)
