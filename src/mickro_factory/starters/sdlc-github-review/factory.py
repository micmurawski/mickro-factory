"""The SDLC starter with GitHub review in the loop: your team approves every stage as a pull request. See README.md.

fac run factory/factory.py --id shop --budget 50

The steps, prompts, skills and commands are those of sdlc/factory.py; how pull requests work, and who may
approve, is in pull_requests.py. Change the settings at the top of both.
"""

from dataclasses import replace

from pull_requests import BASE, PROPOSAL, PROPOSE, land
from sdlc import factory as sdlc

from mickro_factory import Flow, Human, each

CONTEXT = """
People review this work on GitHub. If .factory/comments.md exists, read it: what they asked for there comes
before the requirements, the spec and the task. Do not ask to undo it."""
ONLY_THIS = f"""
Other pull requests were merged since the commit named under "Work under review". Ignore that commit: the change
to review is `git diff --merge-base origin/{BASE}`, and untracked files."""
CHANGELOG = """
Also add an entry to CHANGELOG.md (Keep a Changelog format; create it if missing), and update the README where
user-visible behaviour changed."""


def proposes(step, extra=""):
    """The step, also describing its pull request and answering comments on it."""
    return replace(step, prompt=f"{step.prompt}\n{extra}\n{PROPOSE}", outputs={**step.outputs, "proposal": PROPOSAL})


def reviews(step, extra=""):
    """The reviewing step, knowing what people asked for."""
    return replace(step, prompt=f"{step.prompt}\n{CONTEXT}{extra}")


# The line --------------------------------------------------------------------------------
Specified = land((proposes(sdlc.Spec) * reviews(sdlc.SpecReview)).limit(3), "spec", first=sdlc.Interview)
Planned = land((proposes(sdlc.Plan) * reviews(sdlc.PlanReview)).limit(3), "plan")
Coded = (proposes(sdlc.Code) * sdlc.Tests * sdlc.Lint * reviews(sdlc.TaskReview, ONLY_THIS)).limit(5)
Built = each(land(Coded, "task"), over="tasks", concurrency=3, model=sdlc.SliceTask)
Hardened = land(
    (
        proposes(sdlc.Harden, CHANGELOG) * reviews(sdlc.Verify) * sdlc.Tests * sdlc.Lint * reviews(sdlc.BranchReview)
    ).limit(3),
    "harden",
)
Released = land(proposes(replace(sdlc.ReleasePlan, inputs=["spec"])), "release")

factory = Flow(
    Specified >> Planned >> Built >> Hardened >> Released >> sdlc.Deploy >> sdlc.Monitor,
    Built - "incomplete" >> Human("help", "Some pull requests did not land. Fix the cause, block, fac retry, resume."),
    name="sdlc-github-review",
)
