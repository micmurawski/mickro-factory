"""From an idea to reviewed, merged code, with you approving at each stage. See README.md.

fac run examples/sdlc/factory.py --id shop --budget 30 --input idea="A shop for second-hand books"
"""

from pathlib import Path

from mickro_factory import Check, Claude, Flow, Human, Merge, Pass, Prompts, Step, Task, TaskFile, each

# Your environment ------------------------------------------------------------------------
TESTS = "pytest -q"
LINT = "ruff check ."
COMMANDS = ["Bash(pytest *)", "Bash(ruff *)"]  # what builders may run, besides reading and editing

Deploy = Pass("deploy", "deploy to staging, run smoke tests, then to production behind a flag")
Monitor = Pass("monitor", "watch errors and latency against the baseline; roll back on a regression")
# ------------------------------------------------------------------------------------------

prompts = Prompts("prompts")
PLUGIN = Path(__file__).resolve().parent / "plugin"
READS = ["Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git status *)"]


def claude(*skills: str, runs: list[str] = READS) -> Claude:
    """Claude Code with this recipe's skills. Reviewers only read; builders also run COMMANDS."""
    return Claude(plugins=[PLUGIN], skills=[f"sdlc:{skill}" for skill in skills], allowed_tools=["Skill", *runs])


class SliceTask(Task):
    interfaces: tuple[str, ...] = ()  # what a task provides and uses, so tasks built at once fit


reader = claude()
builder = claude("tdd", "codebase-design", "diagnosing-bugs", "verification-before-completion", runs=READS + COMMANDS)
fixer = claude("diagnosing-bugs", "verification-before-completion", runs=READS + COMMANDS)

Tests = Check("tests", TESTS)
Lint = Check("lint", LINT)

# The steps -------------------------------------------------------------------------------
Interview = Step(
    "interview",
    claude("grilling"),
    prompts.interview,
    inputs=["idea"],
    outputs={"requirements": "REQUIREMENTS.md"},
    interactive=True,
)
Spec = Step("spec", reader, prompts.spec, inputs=["requirements"], outputs={"spec": "SPEC.md"})
SpecReview = Step("spec-review", reader, prompts.spec_review, inputs=["requirements", "spec"])
Plan = Step("plan", reader, prompts.plan, inputs=["spec"], outputs={"tasks": TaskFile("tasks.md", SliceTask)})
PlanReview = Step("plan-review", reader, prompts.plan_review, inputs=["spec", "tasks"])
Code = Step("code", builder, prompts.code, inputs=["task", "spec"])
TaskReview = Step("task-review", reader, prompts.task_review, inputs=["task", "spec"])
Harden = Step("harden", fixer, prompts.harden, inputs=["spec"])
BranchReview = Step("branch-review", claude("code-review"), prompts.branch_review, inputs=["spec"])
PullRequest = Step(
    "pull-request", claude("pr", runs=READS + COMMANDS), prompts.pull_request, inputs=["spec"], outputs={"pr": "PR.md"}
)
ReleasePlan = Step(
    "release-plan",
    claude("shipping-and-launch"),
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
    Built - "incomplete" >> Human("help", "Some tasks did not finish. See why, then fix them or stop."),
    name="sdlc",
)
