"""The bookkeeping of the venture recipe: funding, saving, scoring and the final account. No agent decides here.

What the run learns about its directions is kept beside its journal, in <run>/venture, where sandboxed
agents cannot write. Everything is filed by round, so an old score or ending never counts as a new one.
These functions run on this machine over files that agents wrote: they never execute those files,
follow their links or run their git hooks.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import fmean, stdev
from typing import Any

from pydantic import BaseModel

from mickro_factory import Check, Flow, Host, Reply, Sandbox, Scripted, Step, Task, TaskFile, Turn, Unit, each

BASELINE = "baseline"  # the id under which the unchanged project is scored
HOLDOUT = "holdout"  # the name of the last scoring, on data no agent has seen
MAX_FILE = 5_000_000  # bytes; larger files are left out of a saved direction, and listed
SCRATCH = ".venture"  # in the worktree of a scoring


class Direction(Task):
    hypothesis: str
    test: str  # the cheapest experiment that could disprove it
    kill_if: str  # the observation that ends it, written before any experiment


class Veto(BaseModel):
    id: str
    reason: str


def git(cwd: Path, *args: str, ok: tuple[int, ...] = (0,), text: bool = True) -> Any:
    safe = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "gc.auto=0"]
    done = subprocess.run(["git", *safe, *args], check=False, cwd=cwd, capture_output=True, timeout=300)
    if done.returncode not in ok:
        raise RuntimeError(f"git {' '.join(args)}: {(done.stderr or done.stdout).decode(errors='replace').strip()}")
    return done.stdout.decode(errors="replace") if text else done.stdout


# The run's own records --------------------------------------------------------------------


def run_directory(workspace: Path) -> Path:
    return workspace.parent.parent  # <run>/worktrees/<name>


def events(workspace: Path) -> Iterable[dict]:
    for line in (run_directory(workspace) / "journal.jsonl").read_text(encoding="utf-8").splitlines():
        yield json.loads(line)


def started(workspace: Path) -> dict:
    return next(event for event in events(workspace) if event["kind"] == "run_start")


def spent(workspace: Path, inside: str = "") -> tuple[float, int]:
    """Dollars and tokens of the finished turns whose path contains `inside`."""
    costs = [event for event in events(workspace) if event["kind"] == "cost" and inside in event["path"]]
    return sum(event["usd"] for event in costs), sum(event.get("tokens", 0) for event in costs)


def record(workspace: Path, kind: str, stage: str, id: str, value: Any) -> None:
    path = run_directory(workspace) / "venture" / kind / stage / f"{id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(path)


def recorded(workspace: Path, kind: str, stage: str, id: str) -> Any:
    path = run_directory(workspace) / "venture" / kind / stage / f"{id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def saved_branch(workspace: Path, id: str) -> str:
    return f"factory/{run_directory(workspace).name}/saved/{id}"


def code(name: str, function: Callable[[Turn], Reply], **options: Any) -> Step:
    """A step done by a function: only a Step can write the task list that an each() runs over."""
    return Step(name, Scripted(function), "Code does this, not an agent.", repairs=0, **options)


def tasks(ids: Iterable[str], goal: str) -> list[dict]:
    return [{"id": id, "goal": goal, "acceptance": ["it has a score"]} for id in ids]


def write(workspace: Path, name: str, value: Any) -> None:
    path = workspace / "venture" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, indent=2) + "\n", encoding="utf-8")


# A direction's work: started, saved, collected ----------------------------------------------


def start(check) -> list[str]:
    """Continue from the direction's saved work: every round and every scoring has a new worktree."""
    work, branch = check.workspace, saved_branch(check.workspace, check.artifacts["task"]["id"])
    git(work, "merge", "--abort", ok=(0, 128))  # what a killed run may have left half done
    if git(work, "for-each-ref", f"refs/heads/{branch}"):
        git(work, "merge", "--quiet", "--no-edit", branch)
    return []


def _own_folder(work: Path, id: str) -> Path:
    """The direction's folder, with no link on the way that could lead out of the worktree."""
    path = work
    for part in ("venture", "directions", id):
        path = path / part
        if path.is_symlink():
            path.unlink()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _text(path: Path) -> str:
    """An agent's file, unless it is a link or something else that is not a plain file."""
    if path.is_symlink():
        path.unlink()
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _keep_lessons(folder: Path, before: str, stage: str, ending: str) -> None:
    """Entries are only added: restore what was removed, and leave a stub when nothing was learned."""
    path, log = folder / "LESSONS.md", _text(folder / "LOG.md")
    now = _text(path)
    if not now.startswith(before):
        now = f"{before.rstrip()}\n\n{now}"
    if now.strip() == before.strip():
        tail = "\n".join(f"> {line}" for line in log.strip().splitlines()[-5:]) or "> The log is empty."
        now = f"{before.rstrip()}\n\n## No lesson was written in {stage} ({ending})\n\nThe log ends:\n\n{tail}\n"
    path.write_text(now.lstrip(), encoding="utf-8")


def _set_nested_repositories_aside(work: Path, id: str) -> list[str]:
    """Move their .git away, so the files are saved as plain files and git never reads their configuration."""
    found = []
    for directory, folders, files in os.walk(work):
        if Path(directory) == work:
            folders[:] = [name for name in folders if name != ".git"]
        elif ".git" in (*folders, *files):
            nested = Path(directory) / ".git"
            aside = run_directory(work) / "venture" / "set-aside" / id / f"{nested.parent.name}-{nested.lstat().st_ino}"
            aside.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(nested, aside)
            found.append(str(nested.relative_to(work)))
            folders[:] = [name for name in folders if name != ".git"]
    return found


def save(stage: str, ending: str, evaluator: str) -> Check:
    """Commit the direction's work to its own branch, and record how its round ended."""

    def run(check) -> list[str]:
        work, id = check.workspace, check.artifacts["task"]["id"]
        folder = _own_folder(work, id)
        own, main = folder.relative_to(work), f"factory/{run_directory(work).name}/main"
        before = git(work, "show", f"{main}:{own}/LESSONS.md", ok=(0, 128))
        _keep_lessons(folder, before, stage, ending)
        left_out = _set_nested_repositories_aside(work, id)
        git(work, "add", "-A")
        # The shared files and the evaluator are not a direction's to change.
        git(work, "reset", "-q", main, "--", "venture", f":(exclude){own}", evaluator)
        for name in filter(None, git(work, "diff", "--cached", "--name-only", "--diff-filter=d", "-z").split("\0")):
            if (work / name).is_symlink() or not (work / name).exists():
                continue
            if (work / name).stat().st_size > MAX_FILE:
                git(work, "--literal-pathspecs", "reset", "-q", "HEAD", "--", name)
                left_out.append(name)
        if git(work, "diff", "--cached", "--name-only"):
            git(work, "commit", "-qm", f"venture: {id}, {stage}: {ending}")
        commit = git(work, "rev-parse", "HEAD").strip()
        git(work, "update-ref", f"refs/heads/{saved_branch(work, id)}", commit)
        record(work, "endings", stage, id, {"ending": ending, "commit": commit, "left_out": left_out})
        return []

    return Check(f"save-{ending}", run, inputs=["task"])


def lessons_index(work: Path) -> str:
    """One line per lesson, linking to the direction that learned it."""
    lines = []
    for path in sorted((work / "venture" / "directions").glob("*/LESSONS.md")):
        for title in re.findall(r"^##\s+(.+?)\s*$", path.read_text(encoding="utf-8"), re.MULTILINE):
            lines.append(f"- [{path.parent.name}](directions/{path.parent.name}/LESSONS.md): {title[:200]}")
    note = "Hints, not verdicts: each holds only for the conditions in its entry. Generated; do not edit."
    return "\n".join(["# Lessons learned", "", note, "", *(lines or ["None yet."]), ""])


# Commands that run or score a direction, in the sandbox --------------------------------------


def with_data(box: Sandbox, path: Path | None) -> Sandbox:
    """The sandbox for a command: no network, and `path` readable."""
    if isinstance(box, Host):
        return box  # ready() refuses it before anything runs
    offline = {"network": False} if hasattr(box, "hide") else {"checks_network": "none"}
    return replace(box, read_only=[*box.read_only, *([path] if path else [])], **offline)


def _plain_files(root: Path) -> bool:
    """Whether outputs are ordinary files: a link could stand in for the answers, or for another file."""
    for path in (root, *root.rglob("*")):
        found = path.lstat()
        if not (stat.S_ISDIR(found.st_mode) or (stat.S_ISREG(found.st_mode) and found.st_nlink == 1)):
            return False
    return True


@dataclass(frozen=True)
class Evaluation:
    """How a direction is scored. Its code runs in one command and its outputs are scored in another."""

    run: str
    score: str
    evaluator: str
    holdout: Path
    seeds: Sequence[int]
    timeout: float
    higher_is_better: bool
    min_margin: float
    sandbox: Sandbox
    concurrency: int

    def each(self, stage: str, over: str) -> Unit:
        """Score every task of `over`, as `stage`: a round, or the holdout."""
        private = self.holdout if stage == HOLDOUT else None
        inputs = shlex.quote(str(private / "inputs")) if private else f'"$PWD"/{shlex.quote(self.evaluator)}/dev/inputs'
        seeds = " ".join(map(str, self.seeds))
        produce = (
            f"rm -rf {SCRATCH} && mkdir -p {SCRATCH}/out && export INPUTS={inputs}\n"
            f'for SEED in {seeds}; do export SEED OUTPUT="$PWD/{SCRATCH}/out/$SEED"; ( {self.run} ) || exit 1; done'
        )
        data = shlex.quote(str(private)) if private else '"$PWD"/dev'
        score = (
            f"cd {SCRATCH}/approved/{shlex.quote(self.evaluator)} || exit 1\n"
            f'scratch="${{PWD%/approved/*}}"; export INPUTS={data}/inputs ANSWERS={data}/answers\n'
            f'for SEED in {seeds}; do export SEED OUTPUT="$scratch/out/$SEED"; '
            f'( {self.score} ) > "$scratch/score/$SEED" || exit 1; done'
        )
        body = (
            Check("start", start, inputs=["task"])
            >> Check(
                "produce",
                produce,
                timeout=self.timeout,
                sandbox=with_data(self.sandbox, private and private / "inputs"),
            )
            >> Check("seal", self._seal)
            >> Check("score", score, timeout=self.timeout, sandbox=with_data(self.sandbox, private))
            >> Check("record", self._record(stage), inputs=["task"])
        )
        return each(Flow(body, name="scoring"), over=over, name=f"score-{stage}", concurrency=self.concurrency)

    def _seal(self, check) -> list[str]:
        """Between the two commands: check the outputs, and put the approved evaluator beside them."""
        scratch = check.workspace / SCRATCH
        if scratch.is_symlink() or not scratch.is_dir():
            return [f"{SCRATCH} is not a directory any more"]
        for path in scratch.iterdir():
            if path.name != "out":
                shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
        missing = [seed for seed in self.seeds if not os.path.lexists(scratch / "out" / str(seed))]
        if missing:
            return [f"No output was written for seed {', '.join(map(str, missing))}"]
        if not _plain_files(scratch / "out"):
            return ["The outputs must be plain files, without links"]
        for name in ("approved", "score"):
            (scratch / name).mkdir()
        archive = git(check.workspace, "archive", started(check.workspace)["base"], self.evaluator, text=False)
        subprocess.run(["tar", "-x", "-C", str(scratch / "approved")], input=archive, check=True, timeout=300)
        return []

    def _record(self, stage: str):
        def run(check) -> list[str]:
            scores = []
            for seed in self.seeds:
                text = (check.workspace / SCRATCH / "score" / str(seed)).read_text(errors="replace").strip()
                try:
                    scores.append(float(text))
                except ValueError:
                    return [f"The score for seed {seed} must be one number, not {text[:200]!r}"]
            if not all(map(math.isfinite, scores)):
                return [f"The scores must be finite: {scores}"]
            record(check.workspace, "scores", stage, check.artifacts["task"]["id"], scores)
            return []

        return run

    def result(self, workspace: Path, stage: str, id: str) -> float | None:
        scores = recorded(workspace, "scores", stage, id)
        return fmean(scores) if scores else None

    def margin(self, workspace: Path, stage: str) -> float:
        """Two standard errors of a difference between means, from how much the baseline varies by seed."""
        scores = recorded(workspace, "scores", stage, BASELINE)
        noise = stdev(scores) * math.sqrt(2 / len(scores)) if len(scores) > 1 else 0.0
        return max(self.min_margin, 2 * noise)

    def gain(self, workspace: Path, stage: str, id: str) -> float | None:
        """How much better than the baseline, on the same data and seeds; the baseline of a round is the first one."""
        score = self.result(workspace, stage, id)
        base = self.result(workspace, stage if stage == HOLDOUT else BASELINE, BASELINE)
        if score is None or base is None:
            return None
        return score - base if self.higher_is_better else base - score


# The decisions --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Portfolio:
    evaluation: Evaluation
    width: Sequence[int]  # directions in each round
    limit_usd: float  # for exploration: no new experiment starts above it
    limit_tokens: int

    @property
    def last(self) -> int:
        return len(self.width)

    def ready(self, turn: Turn) -> Reply:
        """Refuse a run that could not be trusted, before it costs anything."""
        ev, source, problems = self.evaluation, Path(started(turn.cwd)["source"]), []
        if isinstance(ev.sandbox, Host):
            problems.append("SANDBOX is Host, which hides nothing: agents could read the holdout")
        for name in ("inputs", "answers"):
            if not git(turn.cwd, "ls-tree", "-r", "HEAD", f"{ev.evaluator}/dev/{name}/"):
                problems.append(f"Commit {ev.evaluator}/dev/{name}/, the data the rounds are scored on")
            if not (ev.holdout / name).is_dir():
                problems.append(f"There is no {ev.holdout / name}, the data only the winner is scored on")
        if ev.holdout.is_relative_to(source) or ev.holdout.is_relative_to(run_directory(turn.cwd)):
            problems.append(f"{ev.holdout} must be outside the repository and the run, where agents can read")
        if problems:
            return Reply("blocked", feedback="\n".join(problems))
        write(turn.cwd, "baseline.json", tasks([BASELINE], "The project as it is"))
        return Reply("done")

    def measure(self, turn: Turn) -> Reply:
        ev, scores = self.evaluation, recorded(turn.cwd, "scores", BASELINE, BASELINE)
        better = "Higher" if ev.higher_is_better else "Lower"
        write(
            turn.cwd,
            "BASELINE.md",
            f"# Baseline\n\nThe unchanged project scores **{fmean(scores):g}** on average. {better} is better.\n\n"
            f"- Scores by seed: {', '.join(f'{score:g}' for score in scores)}\n"
            f"- Margin a direction must win by: **{ev.margin(turn.cwd, BASELINE):g}**\n",
        )
        return Reply("done")

    def proposed(self, check) -> list[str]:
        found = check.artifacts["directions"]
        problems = [f"{d['id']} must not depend on another direction" for d in found if d.get("depends_on")]
        if len(found) > self.width[0]:
            problems.append(f"Propose at most {self.width[0]} directions, not {len(found)}")
        if any(d["id"] == BASELINE for d in found):
            problems.append(f"{BASELINE!r} is reserved; choose another id")
        base = started(check.workspace)["base"]
        if changed := git(check.workspace, "diff", "--name-only", base, "--", ".", ":(exclude)venture").split():
            problems.append(f"Every direction starts from the same project: undo the changes to {', '.join(changed)}")
        return problems

    def over_limit(self, workspace: Path) -> str:
        usd, used = spent(workspace)
        if usd >= self.limit_usd:
            return f"Exploration stopped at its limit: ${usd:.2f} of ${self.limit_usd:.2f} spent"
        if used >= self.limit_tokens:
            return f"Exploration stopped at its limit: {used:,} of {self.limit_tokens:,} tokens used"
        return ""

    def affordable(self, check) -> list[str]:
        return [reason] if (reason := self.over_limit(check.workspace)) else []

    def _ranked(self, workspace: Path, number: int, directions: Sequence[dict]) -> list[tuple[float, dict]]:
        """Directions that ended round `number` normally and have a score from it, the best first."""
        found = []
        for direction in directions:
            ending = recorded(workspace, "endings", f"round-{number}", direction["id"]) or {}
            gain = self.evaluation.gain(workspace, f"round-{number}", direction["id"])
            if ending.get("ending") == "ended" and gain is not None:
                found.append((gain, direction))
        return sorted(found, key=lambda item: -item[0])

    def fund(self, number: int) -> Step:
        """Choose who is in round `number`. One experiment is noisy, so no margin is asked before the last."""
        known = "directions" if number == 1 else f"funded-{number - 1}"

        def run(turn: Turn) -> Reply:
            if reason := self.over_limit(turn.cwd):
                return Reply("close", feedback=reason)
            found = turn.inputs[known]
            if number > 1:
                found = [direction for _, direction in self._ranked(turn.cwd, number - 1, found)]
            if not found:
                return Reply("close", feedback=f"No direction could be scored in round {number - 1}")
            write(turn.cwd, f"funded-{number}.json", found[: self.width[number - 1]])
            return Reply("done")

        output = TaskFile(f"venture/funded-{number}.json", Direction)
        return code(f"fund-{number}", run, inputs=[known], outputs={f"funded-{number}": output}, routes=["close"])

    def collect(self, number: int) -> Step:
        """Bring back lessons, never code, and list who can be scored."""
        stage = f"round-{number}"

        def run(turn: Turn) -> Reply:
            ended = []
            for direction in turn.inputs[f"funded-{number}"]:
                id = direction["id"]
                if not (ending := recorded(turn.cwd, "endings", stage, id)):
                    continue
                own = f"directions/{id}/LESSONS.md"
                write(turn.cwd, own, git(turn.cwd, "show", f"{ending['commit']}:venture/{own}"))
                if ending["ending"] == "ended":
                    ended.append(id)
            write(turn.cwd, "LESSONS.md", lessons_index(turn.cwd))
            if not ended:
                return Reply("close", feedback=f"No direction was left to score after round {number}")
            write(turn.cwd, f"scored-{number}.json", tasks(ended, f"Score its work after round {number}"))
            return Reply("done")

        output = TaskFile(f"venture/scored-{number}.json")
        name = f"collect-{number}"
        return code(name, run, inputs=[f"funded-{number}"], outputs={f"scored-{number}": output}, routes=["close"])

    def finalists(self, turn: Turn) -> Reply:
        """The directions that beat the baseline by the margin in the last round."""
        margin, found = self.evaluation.margin(turn.cwd, BASELINE), []
        for gain, direction in self._ranked(turn.cwd, self.last, turn.inputs[f"funded-{self.last}"]):
            if gain > margin:
                work = f"Its work is on the branch {saved_branch(turn.cwd, direction['id'])}."
                goal = f"{direction['goal']}\n\nIt beat the baseline by {gain:g}; the margin is {margin:g}. {work}"
                found.append({**direction, "goal": goal})
        if not found:
            return Reply("close", feedback=f"No direction beat the baseline by more than the margin, {margin:g}")
        write(turn.cwd, "finalists.json", found)
        return Reply("done")

    def pick(self, turn: Turn) -> Reply:
        """The best finalist that the critic did not veto."""
        vetoed = {veto["id"] for veto in turn.inputs["vetoes"]}
        left = [direction["id"] for direction in turn.inputs["finalists"] if direction["id"] not in vetoed]
        if not left:
            return Reply("close", feedback="The critic vetoed every finalist")
        write(turn.cwd, "winner.json", tasks(left[:1], "The best finalist"))
        write(turn.cwd, "validation.json", tasks([left[0], BASELINE], "Score it once on the holdout"))
        return Reply("done")

    def decide(self, turn: Turn) -> Reply:
        ev, id = self.evaluation, turn.inputs["winner"][0]["id"]
        if self._passed(turn.cwd, id):
            return Reply("done")
        gain = ev.gain(turn.cwd, HOLDOUT, id)
        if gain is None:
            return Reply("refuted", feedback=f"{id} was not validated: it or the baseline has no holdout score")
        margin = ev.margin(turn.cwd, HOLDOUT)
        text = f"{id} failed validation: its gain on the holdout is {gain:g}, and the margin {margin:g}"
        return Reply("refuted", feedback=text)

    def _passed(self, workspace: Path, id: str) -> bool:
        gain = self.evaluation.gain(workspace, HOLDOUT, id)
        return gain is not None and gain > self.evaluation.margin(workspace, HOLDOUT)

    def account(self, turn: Turn) -> Reply:
        """Write what happened, from the records. A step that ended early says why in the feedback."""
        work, ev = turn.cwd, self.evaluation
        winner = _load(work, "winner.json")
        verdict, merged = f"No validated result. {turn.feedback.strip()}", None
        if winner and self._passed(work, winner[0]["id"]):
            id = winner[0]["id"]
            merged = None if turn.feedback else id
            verdict = (
                f"{id} is validated: on the holdout it beats the baseline by {ev.gain(work, HOLDOUT, id):g}"
                f" (margin {ev.margin(work, HOLDOUT):g})."
            ) + (f" It was not merged: {turn.feedback}" if turn.feedback else "")
        verdict = " ".join(verdict.split())
        rows, defunded = [], []
        for direction in _load(work, "directions.json"):
            reached, reason = self._fate(work, direction["id"])
            stages = [f"round-{number}" for number in range(1, self.last + 1)]
            gains = [ev.gain(work, stage, direction["id"]) for stage in stages]
            cells = [f"{gain:+g}" if gain is not None else "" for gain in gains]
            usd, used = spent(work, f"[{direction['id']}]")
            won = direction["id"] == merged
            rows.append(
                [direction["id"], *cells, "**validated, merged**" if won else reason, f"${usd:.2f}", f"{used:,}"]
            )
            if won:
                continue
            ending = recorded(work, "endings", f"round-{reached}", direction["id"]) or {}
            lines = [f"## {direction['id']}", "", f"- Why: {reason}", f"- Hypothesis: {direction['hypothesis']}"]
            lines.append(f"- Reached: {f'round {reached}' if reached else 'no round'}; ${usd:.2f}, {used:,} tokens")
            if git(work, "for-each-ref", f"refs/heads/{(branch := saved_branch(work, direction['id']))}"):
                commit = git(work, "rev-parse", "--short", branch).strip()
                lines.append(f"- Work: branch `{branch}`, commit `{commit}`")
            if ending.get("left_out"):
                lines.append(f"- Left out of the branch: {', '.join(f'`{name}`' for name in ending['left_out'])}")
            defunded.append("\n".join(lines))
        head = ["Direction", *(f"Gain, round {n}" for n in range(1, self.last + 1)), "Outcome", "Cost", "Tokens"]
        table = "\n".join(f"| {' | '.join(row)} |" for row in [head, ["---"] * len(head), *rows])
        usd, used = spent(work)
        write(
            work,
            "RESULT.md",
            f"# Result\n\n{verdict}\n\nGains over the baseline in a round chose the winner, so they flatter it;"
            f" only the holdout measures it.\n\n{table}\n\nThe run so far: ${usd:.2f}, {used:,} tokens. Turns that"
            " timed out or were stopped are not counted.\n",
        )
        intro = "Defunded, not deleted. Outcompeted and stopped directions may still be right."
        write(work, "DEFUNDED.md", "\n\n".join(["# Defunded directions", intro, *(defunded or ["None."])]) + "\n")
        write(work, "LESSONS.md", lessons_index(work))
        return Reply("done", summary=verdict)

    def _fate(self, work: Path, id: str) -> tuple[int, str]:
        """The last round a direction was in, and why it went no further."""
        rounds = [n for n in range(1, self.last + 1) if id in {d["id"] for d in _load(work, f"funded-{n}.json")}]
        if not rounds:
            return 0, "stopped: never funded"
        reached = rounds[-1]
        ending = (recorded(work, "endings", f"round-{reached}", id) or {}).get("ending", "failed")
        if ending != "ended":
            return reached, ending
        if veto := next((veto["reason"] for veto in _load(work, "vetoes.json") if veto["id"] == id), None):
            return reached, f"vetoed: {' '.join(veto.split())}"
        gain = self.evaluation.gain(work, f"round-{reached}", id)
        if gain is None:
            return reached, "failed: it could not be scored"
        if id in {task["id"] for task in _load(work, "winner.json")}:
            return reached, "validated, but not merged" if self._passed(work, id) else "failed validation"
        if reached == self.last:
            beaten = gain > self.evaluation.margin(work, BASELINE)
            return reached, "outcompeted" if beaten else "outcompeted: below the margin"
        return reached, "outcompeted" if _load(work, f"funded-{reached + 1}.json") else "stopped: the limit was reached"

    def honest(self, check) -> list[str]:
        """The report states the measured verdict, word for word."""
        folder = check.workspace / "venture"
        verdict = (folder / "RESULT.md").read_text(encoding="utf-8").split("\n\n")[1]
        report = folder / "REPORT.md"
        text = " ".join(report.read_text(encoding="utf-8").split()) if report.is_file() else ""
        return [] if verdict in text else [f"venture/REPORT.md must contain this sentence, unchanged: {verdict}"]


def _load(work: Path, name: str) -> list[dict]:
    path = work / "venture" / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
