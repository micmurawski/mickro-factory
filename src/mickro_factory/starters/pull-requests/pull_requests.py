"""Pull requests as a stage of a factory: `land(work, "name")` proposes what `work` makes, and gets it merged.

It waits for comments, and has the agent change the work or answer why not. It also has it fix failing checks
and conflicts. It merges when a reviewer has approved the latest commit, nothing is left to answer, and GitHub
says it can be merged. Waiting calls no models, and a stopped run can be resumed.

Needs the GitHub CLI (`gh auth login`) and a remote named `origin`. The agents never get GitHub access: they
edit files, and the functions below push, answer and merge as the account `gh` is logged in with.
"""

import asyncio
import json
import os
import re
import shutil
from functools import partial

from pydantic import BaseModel

from mickro_factory import Check, Flow, JsonFile
from mickro_factory.git import safe_git_options

# Your environment ------------------------------------------------------------------------
BASE = "main"  # pull requests start from this branch and are merged into it
MERGE = "--squash"  # or --merge, --rebase
WAIT = 5 * 60  # seconds after each push before looking, so reviewers can finish and checks can start
POLL = 60  # seconds between looks after that
REVIEWERS = []  # who is asked to review: ["ann", "acme/backend"]
ROUNDS = 20  # how often one pull request may go back to the agent
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}  # whose comments count: anyone can write on a public repository
APPROVE = "/approve"  # a comment that approves, as GitHub does not let you approve your own pull request
# ------------------------------------------------------------------------------------------

MARK = "<!-- mickro-factory:"  # hidden in our answers, to tell them from comments written by people
QUERY = """
query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(headRefName: $branch, first: 1, orderBy: {field: CREATED_AT, direction: DESC}) { nodes {
      number url state mergeable mergeStateStatus headRefOid
      latestOpinionatedReviews(first: 100, writersOnly: true) { nodes { state commit { oid } } }
      reviews(last: 100) { nodes { id body authorAssociation viewerDidAuthor author { login } } }
      comments(last: 100) { nodes { id body createdAt authorAssociation viewerDidAuthor author { login } } }
      reviewThreads(last: 100) { nodes { id isResolved path line
        comments(last: 50) { nodes { body authorAssociation viewerDidAuthor author { login } } } } }
      commits(last: 1) { nodes { commit { committedDate statusCheckRollup { contexts(first: 100) { nodes {
        ... on CheckRun { name conclusion detailsUrl }
        ... on StatusContext { context state targetUrl } } } } } } }
    } }
  }
}"""
ANSWER_THREAD = """
mutation($id: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $id, body: $body}) { clientMutationId }
}"""


class CommandError(RuntimeError):
    pass


async def run(cwd, *command, ok=(0,)) -> str:
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate()
    if process.returncode not in ok:
        raise CommandError(f"{' '.join(command[:3])}: {(err or out).decode(errors='replace').strip()}")
    return out.decode(errors="replace").strip()


async def gh(cwd, *args) -> str:
    return await run(cwd, "gh", *args)


async def git(cwd, *args, ok=(0,)) -> str:
    # Hooks and configured Git drivers can execute files from the workspace.
    return await run(cwd, "git", *safe_git_options(cwd), *args, ok=ok)


fetching = asyncio.Lock()  # tasks share one repository, and two fetches at once can fail


async def fetch(cwd) -> None:
    async with fetching:
        await git(cwd, "fetch", "--quiet", "--prune", "origin")


async def branch_of(cwd, stage) -> str:
    """The branch on GitHub. Stages that share a worktree each have their own."""
    return f"{await git(cwd, 'branch', '--show-current')}-{stage}"


async def pull_request(cwd, stage) -> dict | None:
    """The newest pull request of this stage, with everything needed to decide what is next."""
    fields = ["-F", "owner={owner}", "-F", "name={repo}", "-f", f"branch={await branch_of(cwd, stage)}"]
    answer = await gh(cwd, "api", "graphql", *fields, "-f", f"query={QUERY}")
    found = json.loads(answer)["data"]["repository"]["pullRequests"]["nodes"]
    return found[0] if found else None


# Reading a pull request ------------------------------------------------------------------
def ours(comment) -> bool:
    return comment["viewerDidAuthor"] and MARK in comment["body"]


def trusted(comment) -> bool:
    return comment["authorAssociation"] in TRUSTED and not ours(comment)


def quote(comment) -> str:
    return f"{(comment['author'] or {}).get('login', 'ghost')}: {comment['body'].strip()}"


def unanswered(pr) -> dict[str, str]:
    """Comments from trusted people that still need an answer, by id."""
    found = {}
    for thread in pr["reviewThreads"]["nodes"]:
        talk = [c for c in thread["comments"]["nodes"] if ours(c) or trusted(c)]
        if talk and not thread["isResolved"] and not ours(talk[-1]):
            place = f"{thread['path']}:{thread['line'] or '(outdated)'}"
            found[thread["id"]] = "\n".join([place, *map(quote, talk)])
    answers = "\n".join(c["body"] for c in pr["comments"]["nodes"] if ours(c))
    for comment in (*pr["reviews"]["nodes"], *pr["comments"]["nodes"]):
        text = comment["body"].strip()
        if trusted(comment) and text not in {"", APPROVE} and f"{MARK}{comment['id']} " not in answers:
            found[comment["id"]] = quote(comment)
    return found


def approved(pr) -> bool:
    """Whether someone approved the latest commit, and nobody still asks for changes."""
    reviews = pr["latestOpinionatedReviews"]["nodes"]
    if any(review["state"] == "CHANGES_REQUESTED" for review in reviews):
        return False
    pushed = pr["commits"]["nodes"][0]["commit"]["committedDate"]
    return any(
        review["state"] == "APPROVED" and (review["commit"] or {}).get("oid") == pr["headRefOid"] for review in reviews
    ) or any(
        trusted(comment) and comment["body"].strip() == APPROVE and comment["createdAt"] > pushed
        for comment in pr["comments"]["nodes"]
    )


async def failures(cwd, pr) -> list[str]:
    """Checks that failed on the latest commit, with the end of their log when it is on GitHub Actions."""
    rollup = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"] or {"contexts": {"nodes": []}}
    found = []
    for check in rollup["contexts"]["nodes"]:
        result = check.get("conclusion") or check.get("state")
        if result not in {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE"}:
            continue
        url = check.get("detailsUrl") or check.get("targetUrl") or ""
        text = f"### {check.get('name') or check.get('context')}: {result} {url}"
        if job := re.search(r"/actions/runs/\d+/job/(\d+)", url):
            try:
                text += "\n" + (await gh(cwd, "run", "view", "--job", job[1], "--log-failed"))[-4000:]
            except CommandError as exc:  # e.g. logs are not ready until the whole workflow has ended
                text += f"\n(no log: {exc})"
        found.append(text)
    return found


# Changing a pull request -----------------------------------------------------------------
async def conflicted(cwd) -> list[str]:
    return (await git(cwd, "diff", "--name-only", "--diff-filter=U")).splitlines()


async def commit(cwd, message) -> list[str]:
    """Commit the agent's work, and finish a merge it resolved. Returns files that still have conflicts."""
    marked = [f for f in await conflicted(cwd) if (cwd / f).is_file() and b"<<<<<<< " in (cwd / f).read_bytes()]
    if marked:
        return marked
    await git(cwd, "add", "-A", "--", ".", ":(exclude).factory")
    merging = await git(cwd, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", ok=(0, 1))
    if merging or await git(cwd, "diff", "--cached", "--name-only"):
        await git(cwd, "commit", "--quiet", "-m", message)
    return []


async def merge_in(cwd, ref) -> list[str]:
    """Merge a branch of origin into the task's branch. Returns conflicted files, left for the agent."""
    if not await git(cwd, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", ok=(0, 1)):
        try:
            await git(cwd, "merge", "--quiet", "--no-edit", f"origin/{ref}")
        except CommandError:
            if not await conflicted(cwd):
                raise
    return await conflicted(cwd)


async def pull(cwd, stage) -> list[str]:
    """Take in commits that people pushed to the pull request. Returns conflicted files."""
    await fetch(cwd)
    branch = await branch_of(cwd, stage)
    pushed = await git(cwd, "branch", "--remotes", "--list", f"origin/{branch}")
    return await merge_in(cwd, branch) if pushed else []


async def push(cwd, stage) -> list[str]:
    if files := await pull(cwd, stage):
        return files
    await git(cwd, "push", "--quiet", "origin", f"HEAD:refs/heads/{await branch_of(cwd, stage)}")
    return []


def conflict(files) -> list[str]:
    return ["Resolve the merge conflicts, keeping what both sides intended. Remove the markers in:", *files]


# The steps -------------------------------------------------------------------------------
class Answer(BaseModel):
    id: str
    body: str


class Proposal(BaseModel):
    title: str
    body: str
    answers: list[Answer] = []


async def start(stage, check):
    """Begin at the newest BASE, which has every pull request that was merged before this one."""
    cwd = check.workspace
    pr = await pull_request(cwd, stage)
    await fetch(cwd)
    ref = await branch_of(cwd, stage) if pr and pr["state"] == "OPEN" else BASE  # open already: the stage is retried
    await git(cwd, "reset", "--quiet", "--hard", f"origin/{ref}")
    shutil.rmtree(cwd / ".factory", ignore_errors=True)  # notes of an earlier stage
    return []


async def publish(stage, check):
    """Push the work, open the pull request if there is none, and post the agent's answers."""
    cwd, proposal = check.workspace, Proposal.model_validate(check.artifacts["proposal"])
    if files := await commit(cwd, proposal.title):
        return conflict(files)
    pr = await pull_request(cwd, stage)
    new = pr is None or pr["state"] != "OPEN"
    if new and not await git(cwd, "diff", "--name-only", f"origin/{BASE}...HEAD"):
        return ["Nothing was changed, so there is nothing to propose. Do the work first."]
    if files := await push(cwd, stage):
        return conflict(files)
    if new:
        text = ["--title", proposal.title, "--body", proposal.body]
        text += [part for name in REVIEWERS for part in ("--reviewer", name)]
        await gh(cwd, "pr", "create", "--base", BASE, "--head", await branch_of(cwd, stage), *text)
        return []
    waiting, threads = unanswered(pr), {thread["id"] for thread in pr["reviewThreads"]["nodes"]}
    for answer in proposal.answers:
        if answer.id not in waiting:  # answered in an earlier round
            continue
        body = f"{answer.body}\n\n{MARK}{answer.id} -->"
        if answer.id in threads:
            await gh(
                cwd, "api", "graphql", "-f", f"id={answer.id}", "-f", f"body={body}", "-f", f"query={ANSWER_THREAD}"
            )
        else:
            quoted = "\n".join(f"> {line}" for line in waiting[answer.id].splitlines())
            await gh(cwd, "pr", "comment", str(pr["number"]), "--body", f"{quoted}\n\n{body}")
    return []


async def wait(check):
    """Leave people time to write all their comments, so that they are addressed together."""
    await asyncio.sleep(WAIT)
    return []


async def merged(stage, check):
    """Wait until the pull request is merged, and merge it when it is ready. Problems go to the agent."""
    errors = 0
    while True:
        try:
            problems = await look(check.workspace, stage)
            errors = 0
        except CommandError:  # the network can fail during a wait of days; a lasting problem ends the step
            errors += 1
            if errors == 10:
                raise
            problems = None
        if problems:  # kept for the agents that review the next round
            with (check.workspace / ".factory" / "comments.md").open("a") as notes:
                notes.write("\n".join(problems) + "\n\n")
        if problems is not None:
            return problems
        await asyncio.sleep(POLL)


async def look(cwd, stage) -> list[str] | None:
    """What the agent must do, [] when the pull request is merged, or None to keep waiting."""
    pr = await pull_request(cwd, stage)
    if pr is None or pr["state"] == "CLOSED":
        raise ValueError(
            f"The pull request was closed without merging: {pr['url'] if pr else await branch_of(cwd, stage)}"
        )
    if pr["state"] == "MERGED":
        await fetch(cwd)
        await git(cwd, "reset", "--quiet", "--hard", f"origin/{BASE}")  # what later stages build on
        return []
    problems = []
    if pr["headRefOid"] != (mine := await git(cwd, "rev-parse", "HEAD")):
        if files := await pull(cwd, stage):
            return conflict(files)
        if changed := (await git(cwd, "diff", "--name-only", mine, "HEAD")).splitlines():
            problems += [
                (
                    "People pushed commits to your pull request; they are in your working directory. Keep their changes, "
                    f"and make the rest agree with them (see `git diff {mine} HEAD`). They changed:"
                ),
                *changed,
            ]
    if comments := unanswered(pr):
        problems += [
            (
                "People commented on your pull request. For each comment, change the code if they are right, or explain "
                "why not; answer questions. Then write .factory/pr.json again with one entry in `answers` per comment: "
                "its id, and a short reply that says what you changed or why you did not. Comments:"
            ),
            *(f"### id: {id}\n{text}" for id, text in comments.items()),
        ]
    if problems:
        return problems
    if pr["mergeable"] == "CONFLICTING" or pr["mergeStateStatus"] == "BEHIND":
        await fetch(cwd)
        if files := await merge_in(cwd, BASE) or await push(cwd, stage):
            return conflict(files)
        return None
    if failed := await failures(cwd, pr):
        return ["Checks failed on your pull request. Fix the cause, or finish as blocked if it is not here:", *failed]
    if approved(pr) and pr["mergeable"] == "MERGEABLE" and pr["mergeStateStatus"] in {"CLEAN", "HAS_HOOKS"}:
        # Only the commit that was approved: a push that arrives now makes this fail.
        await gh(cwd, "pr", "merge", str(pr["number"]), MERGE, "--match-head-commit", pr["headRefOid"])
    return None


def land(work, stage, *, first=None):
    """Put what `work` makes through a pull request: propose it, take comments, and merge it once approved.

    The agent that starts `work` gets the comments. One agent in it writes PROPOSAL as "proposal". `first` runs
    once, before `work`.
    """
    begin = Check("start", partial(start, stage))
    proposed = (work * Check("publish", partial(publish, stage), inputs=["proposal"])).limit(5)
    landed = (proposed * Check("wait", wait) * Check("merged", partial(merged, stage))).limit(ROUNDS)
    return Flow(begin >> first >> landed if first else begin >> landed, name=stage)


PROPOSAL = JsonFile(".factory/pr.json", Proposal)
PROPOSE = """\
Leave your changes uncommitted: they are committed, pushed and proposed for you. When the work is finished, \
describe the pull request in .factory/pr.json: a title in the imperative, and a body that says what changed, why, \
how it was tested, and which questions people must answer. Leave `answers` empty until there are comments."""
