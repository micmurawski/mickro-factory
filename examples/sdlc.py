"""A golden SDLC recipe: from an idea to reviewed, merged, documented code.

    fac run examples/sdlc.py --id shop --budget 30 --input idea="A shop for second-hand books"

Stages, and where you take part:

    interview      you answer questions in rounds                    -> REQUIREMENTS.md
    spec           written, read by a fresh reviewer, you approve    -> SPEC.md
    plan           tasks.md, checked by an analyst, you approve      -> tasks.md
    tasks          each task: code, checks, review, merge, in its own worktree
    harden         the whole change: checks and a two-axis review
    pull request   description and changelog, you approve            -> PR.md, CHANGELOG.md
    release        a release plan you approve, then placeholders for your environment

Adapt the section marked ENVIRONMENT: your check commands, and the Pass placeholders
for deployment and monitoring. Replace a Pass with a Step, a Check or a nested Flow.

Agents get skills from the plugin in sdlc_plugin/, loaded with --plugin-dir, so nothing
is installed on your machine: grilling, tdd, codebase-design, diagnosing-bugs, code-review
and pr (Matt Pocock), verification-before-completion (superpowers) and shipping-and-launch
(Addy Osmani). sdlc_plugin/SOURCES.md lists their exact sources. With Docker, also mount the
plugin: Docker(..., read_only=[sdlc.PLUGIN]).

The prompts are written for this recipe, after ideas from these MIT-licensed collections:
Matt Pocock's skills (github.com/mattpocock/skills: grilling, to-spec, to-tickets, tdd,
code-review, pr), Jesse Vincent's superpowers (github.com/obra/superpowers: brainstorming,
writing-plans, the implementer and reviewer prompts), GitHub Spec Kit (github.com/github/spec-kit:
clarify, analyze), and Addy Osmani's agent-skills (github.com/addyosmani/agent-skills: task
sizing, shipping and launch).
"""

from __future__ import annotations

from functools import reduce
from pathlib import Path

from pydantic import Field

from mickro_factory import Check, Claude, Flow, Human, Merge, Pass, Step, Task, TaskFile, each

# ENVIRONMENT ----------------------------------------------------------------------------
# Commands that judge the work. They run in each task's worktree, and again on the whole change.
CHECKS = {
    "tests": "pytest -q",
    "lint": "ruff check .",
}
# Commands the agents may run, besides editing files.
TOOLS = ["Bash(pytest *)", "Bash(ruff *)", "Bash(git diff *)", "Bash(git log *)", "Bash(git status *)"]
CONCURRENCY = 3
# -----------------------------------------------------------------------------------------

READ_ONLY = ["Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)"]
PLUGIN = Path(__file__).resolve().parent / "sdlc_plugin"


def claude(*skills: str, tools: list[str] | None = None) -> Claude:
    """Claude Code with the recipe's plugin, told which of its skills to use."""
    return Claude(
        plugins=[str(PLUGIN)],
        skills=[f"sdlc:{skill}" for skill in skills],
        allowed_tools=["Skill", *(tools or [])],
    )


class SliceTask(Task):
    """A task as the planner writes it. Interfaces keep tasks built in parallel compatible."""

    interfaces: list[str] = Field(default_factory=list)


INTERVIEW = """
Interview me about the idea with the grilling skill, so that someone who never spoke
to me could build it. Find facts in the repository yourself; ask me only about decisions.
Cover what is easy to forget: what is out of scope, error cases, data that already
exists, performance and security needs, and how we will know it works.

When no open decisions remain, summarise what we agreed and ask me to confirm it.
Then write REQUIREMENTS.md: the problem, the users, numbered requirements, each with
a testable acceptance criterion, what is out of scope, and the decisions we made.
"""

SPEC = """
Write SPEC.md from the requirements, for the engineers who will plan and build it.

Sections:
- Problem and solution, in a few paragraphs.
- User stories, numbered, each with Given/When/Then acceptance scenarios.
- Design decisions: modules and their responsibilities, interfaces between them,
  data model, API contracts, and the alternatives you rejected with one line on why.
  Describe behaviour and boundaries, not file paths or code.
- Testing: which boundaries are tested, with what kind of test, and existing tests to follow.
- Out of scope.
- Open questions: only decisions that the requirements leave open and only a person can make.

Read the repository first, so the design fits the code that exists. Use the words the
requirements use. If you receive review feedback, change the spec to resolve it.
"""

SPEC_REVIEW = """
Read SPEC.md as the engineer who must build it tomorrow, with no other context.
Do not edit any file.

Ask for changes when the spec is ambiguous, contradicts itself or the requirements,
leaves out a requirement, specifies something nobody asked for, or has a story whose
acceptance cannot be tested. Say exactly what to change, quoting the spec.

Questions that only a person can answer are not your concern: they belong in the spec's
Open questions section, which a person reviews next. Approve when the rest is buildable.
"""

PLAN = """
Split the spec into tasks for engineers who each see only their own task and the spec.

Rules for tasks:
- Vertical slices: each task delivers a narrow but complete path through every layer,
  and can be verified on its own. Refactoring that later tasks need comes first.
- Small: one task fits one focused session. Split a task that has more than three
  acceptance criteria, "and" in its goal, or that touches two unrelated parts of the system.
  Fold setup and documentation into the task that needs them.
- Testable: every acceptance criterion is a behaviour a test or command can prove.
  Copy exact values from the spec, such as limits, names and formats. Avoid vague words.
- Interfaces: list what the task provides to others and uses from others, with exact
  names and signatures, so tasks built at the same time fit together.
- Dependencies are real: a task depends on another only if it cannot be done without it.
  Two tasks that would change the same file also depend on each other, so they do not conflict.
- Order: risky and foundational work first. For wide changes, use expand, then migrate
  in batches that each depend on the expansion, then contract after all batches.
- No code and no file paths in goals, except signatures under Interfaces.

Before you finish, check that every requirement in the spec is covered by a task, that
names agree across tasks, and that nothing is left to decide. If the spec still has
open questions that change the plan, finish with blocked and list them.
"""

PLAN_REVIEW = """
Analyse tasks.md against SPEC.md. Do not edit any file.

Ask for changes, quoting the task ids, when:
- a requirement or user story has no task, or a task does something the spec does not ask for;
- a task is too big (more than three acceptance criteria, or two unrelated parts of the system);
- an acceptance criterion cannot be tested, or contradicts the spec;
- a dependency is missing (including two tasks changing the same file) or unnecessary;
- interfaces between tasks disagree on names or signatures.
Approve when none of these apply. Mention nothing else.
"""

CODE = """
Implement your task, exactly as described: no more, no less. Read SPEC.md for context.
Use the tdd skill while you work, diagnosing-bugs when a check fails for a reason you do not
understand, and verification-before-completion before you finish.

Nobody is available to answer questions while you work. The seams to test at are agreed
in SPEC.md's Testing section: use those instead of asking for confirmation.

1. First run the tests, so you know where you start.
2. Work test first: write a test for one acceptance criterion, run it and see it fail
   for the right reason, then write the simplest code that passes. Repeat for each criterion.
   Test behaviour through public interfaces, not implementation details.
3. Provide and use the interfaces exactly as listed in the task.
4. Keep structural changes (renames, moves) separate from behaviour changes.
5. Before finishing, run the whole test suite and the linter, and read your diff.

If you get feedback, fix what it says and nothing else; a failing check is feedback too.
If the task cannot be done as written, because something it depends on is missing or the
task contradicts the spec, finish with blocked and explain. It is better to stop than to guess.
"""

TASK_REVIEW = """
Review the change for this task. Do not edit any file.

Do not trust the summary: read the diff and the tests yourself.
1. Spec compliance: is every acceptance criterion met and tested? Is anything missing,
   anything added that the task did not ask for, or anything misunderstood?
2. Interfaces: does the code provide and use them exactly as the task lists them?
3. Quality: correctness, error handling, clear names, no duplication, tests that would
   fail if the behaviour broke.

Ignore style that the linter checks, and problems that existed before this change.
Ask for changes only for real problems, each with file:line and what to do.
"""

HARDEN = """
All tasks are merged. Make the change work as a whole. Use diagnosing-bugs for failures
you do not understand, and verification-before-completion before you finish.

Run the checks, and fix what fails. Then read the whole change against SPEC.md and fix
integration problems between tasks: mismatched names, duplicated helpers, missing glue,
an acceptance scenario that no single task covered. If you get review feedback, address it.
Change nothing that works and is not mentioned in feedback.
"""

BRANCH_REVIEW = """
Review the whole change since it started, with the code-review skill. Do not edit any file.

For that skill: the fixed point is the commit named under "Work under review" below, the spec
is SPEC.md, and there is no issue tracker. Nobody is available to ask: decide yourself.
Besides its two axes, review security: only issues you are confident can be exploited,
with how.

Before you report a problem, check it again in the code; report only confirmed ones.
Skip nitpicks, what linters catch, and problems that existed before this change.
Ask for changes with file:line and what to do; approve when nothing real remains.
"""

PULL_REQUEST = """
Prepare the change for merging.

Write PR.md with the pr skill. For Evidence, run the checks now and show what they print.
Add an entry to CHANGELOG.md (Keep a Changelog format; create it if missing), and update
the README where user-visible behaviour changed.
"""

RELEASE_PLAN = """
Write RELEASE.md for this change with the shipping-and-launch skill: a checklist to go
through before release, keeping only the items that apply to this change (migrations,
configuration, secrets, dependencies, documentation), how to roll it out in stages, what
to watch afterwards with thresholds that mean "roll back", and the rollback steps.
Mark every step that depends on our environment with TODO, as you cannot see it.
"""

Interview = Step(
    "interview",
    claude("grilling", tools=READ_ONLY),
    INTERVIEW,
    inputs=["idea"],
    outputs={"requirements": "REQUIREMENTS.md"},
    interactive=True,
)
Spec = Step("spec", claude(tools=READ_ONLY), SPEC, inputs=["requirements"], outputs={"spec": "SPEC.md"})
SpecReview = Step("spec-review", claude(tools=READ_ONLY), SPEC_REVIEW, inputs=["requirements", "spec"])
Plan = Step(
    "plan",
    claude(tools=READ_ONLY),
    PLAN,
    inputs=["spec"],
    outputs={"tasks": TaskFile("tasks.md", SliceTask)},
)
PlanReview = Step("plan-review", claude(tools=READ_ONLY), PLAN_REVIEW, inputs=["spec", "tasks"])


def checks(work):
    """work * every check, in the order of CHECKS."""
    return reduce(lambda chain, item: chain * Check(*item), CHECKS.items(), work)


builder = claude("tdd", "codebase-design", "diagnosing-bugs", "verification-before-completion", tools=TOOLS)
Code = Step("code", builder, CODE, inputs=["task", "spec"])
TaskReview = Step("task-review", claude(tools=READ_ONLY), TASK_REVIEW, inputs=["task", "spec"])
Build = (checks(Code) * TaskReview).limit(5).named("build")
Tasks = each(
    Build * Merge(verify=" && ".join(CHECKS.values())),
    over="tasks",
    concurrency=CONCURRENCY,
    model=SliceTask,
)

fixer = claude("diagnosing-bugs", "verification-before-completion", tools=TOOLS)
Harden = Step("harden", fixer, HARDEN, inputs=["spec"])
BranchReview = Step("branch-review", claude("code-review", tools=READ_ONLY), BRANCH_REVIEW, inputs=["spec"])
PullRequest = Step("pull-request", claude("pr", tools=TOOLS), PULL_REQUEST, inputs=["spec"], outputs={"pr": "PR.md"})
ReleasePlan = Step(
    "release-plan",
    claude("shipping-and-launch", tools=READ_ONLY),
    RELEASE_PLAN,
    inputs=["spec", "pr"],
    outputs={"release": "RELEASE.md"},
)

Specified = (Spec * SpecReview).limit(3) * Human("approve-spec", "Answer the spec's open questions, then approve.")
Planned = (Plan * PlanReview).limit(3) * Human("approve-plan", "Is this the right split into tasks?")
Hardened = (checks(Harden) * BranchReview).limit(3).named("hardening")
Proposed = PullRequest * Human("approve-merge", "Read PR.md and the diff. Approve to merge.")
Released = ReleasePlan * Human("approve-release", "Fill in the TODOs in RELEASE.md, then approve.")

# ENVIRONMENT: replace these with your own steps.
Deploy = Pass("deploy", "deploy to staging, run smoke tests, then deploy to production behind a flag")
Monitor = Pass("monitor", "watch error rate and latency against the baseline; route a regression to a rollback")

factory = Flow(
    Interview >> Specified >> Planned >> Tasks >> Hardened >> Proposed >> Released >> Deploy >> Monitor,
    Tasks - "incomplete" >> Human("help", "Some tasks did not finish. See why, then fix them or stop."),
    name="sdlc",
)
