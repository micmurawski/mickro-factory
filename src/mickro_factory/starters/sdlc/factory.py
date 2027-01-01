"""From an interview to reviewed, merged code, with you approving at each stage. See README.md.

fac run factory/factory.py --id shop --budget 30
"""

import os
from pathlib import Path

from mickro_factory import Check, Flow, Human, Merge, Pass, Prompts, Step, Task, TaskFile, agent, each

# Your environment ------------------------------------------------------------------------
TESTS = "pytest -q"
LINT = "ruff check ."
COMMANDS = ["Bash(pytest *)", "Bash(ruff *)"]  # what builders may run, besides reading and editing
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode

Deploy = Pass("deploy", "deploy to staging, run smoke tests, then to production behind a flag")
Monitor = Pass("monitor", "watch errors and latency against the baseline; roll back on a regression")
# ------------------------------------------------------------------------------------------

prompts = Prompts("prompts")
PLUGIN = Path(__file__).resolve().parent / "plugin"
READS = ["Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git status *)"]
CHECKS = f"\n\nThe checks are `{TESTS}` and `{LINT}`."


def worker(skill: str | None = None, *, runs: list[str] = READS):
    """An agent with one skill: the recipe's own, and only that one.

    Reviewers only read; builders also run COMMANDS. The harness is HARNESS: Claude Code and
    OpenCode read the skill from the plugin, the others get its text in the prompt.
    """
    return agent(skill, harness=HARNESS, plugin=PLUGIN, allowed=runs)


class SliceTask(Task):
    interfaces: tuple[str, ...] = ()  # what a task provides and uses, so tasks built at once fit


reader = worker()
planner = worker("codebase-design")
builder = worker("tdd", runs=READS + COMMANDS)
fixer = worker("diagnosing-bugs", runs=READS + COMMANDS)
reviewer = worker("code-review")
verifier = worker("verification-before-completion", runs=READS + COMMANDS)

Tests = Check("tests", TESTS)
Lint = Check("lint", LINT)

# The steps -------------------------------------------------------------------------------
Interview = Step(
    "interview",
    worker("grilling"),
    prompts.interview,
    outputs={"requirements": "REQUIREMENTS.md"},
    interactive=True,
)
Spec = Step("spec", reader, prompts.spec, inputs=["requirements"], outputs={"spec": "SPEC.md"})
SpecReview = Step("spec-review", reader, prompts.spec_review, inputs=["requirements", "spec"])
Plan = Step("plan", planner, prompts.plan, inputs=["spec"], outputs={"tasks": TaskFile("tasks", SliceTask)})
PlanReview = Step("plan-review", reader, prompts.plan_review, inputs=["spec", "tasks"])
Code = Step("code", builder, prompts.code + CHECKS, inputs=["task", "spec"])
TaskReview = Step("task-review", reviewer, prompts.task_review, inputs=["task", "spec"])
Harden = Step("harden", fixer, prompts.harden + CHECKS, inputs=["spec"])
BranchReview = Step("branch-review", verifier, prompts.branch_review + CHECKS, inputs=["spec"])
PullRequest = Step(
    "pull-request", worker("pr", runs=READS + COMMANDS), prompts.pull_request, inputs=["spec"], outputs={"pr": "PR.md"}
)
ReleasePlan = Step(
    "release-plan",
    worker("shipping-and-launch"),
    prompts.release_plan,
    inputs=["spec", "pr"],
    outputs={"release": "RELEASE.md"},
)

# The line --------------------------------------------------------------------------------
Specified = (Spec * SpecReview).limit(3) * Human("approve-spec", "Answer the spec's open questions, then approve.")
Planned = (Plan * PlanReview).limit(3) * Human("approve-plan", "Is this the right split into tasks?")
Built = each(
    (Code * Tests * Lint * TaskReview).limit(5) * Merge(verify=f"{TESTS} && {LINT}"),
    over="tasks",
    concurrency=3,
    model=SliceTask,
)
Hardened = (Harden * Tests * Lint * BranchReview).limit(3)
Proposed = PullRequest * Human("approve-merge", "Read PR.md and the diff. Approve to merge.")
Released = ReleasePlan * Human("approve-release", "Fill in the TODOs in RELEASE.md, then approve.")

factory = Flow(
    Interview >> Specified >> Planned >> Built >> Hardened >> Proposed >> Released >> Deploy >> Monitor,
    Built - "incomplete" >> Human("help", "Some tasks did not finish. Fix the cause, block, fac retry tasks, resume."),
    name="sdlc",
)
