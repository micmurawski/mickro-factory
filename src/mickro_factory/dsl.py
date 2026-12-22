"""Compose units into flows.

    A >> B               when A is done, run B
    A - "blocked" >> B   follow another outcome
    A * B                A works, B judges; repeat until B is done
    each(A, over="x")    run A for every task, respecting dependencies

Expressions are immutable values: nothing is wired until Flow(...) collects them.
"""

from __future__ import annotations

import asyncio
import re
import sys
from abc import ABC, abstractmethod
from collections import Counter, deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import TypeAdapter

from . import git
from .engine import Run, Scope
from .journal import Journal
from .models import (
    BLOCKED,
    DONE,
    EXHAUSTED,
    FAILED,
    INCOMPLETE,
    PERMISSIONS,
    REVISE,
    Artifact,
    Outcome,
    Permissions,
    RunStopped,
    digest,
    slug,
)
from .process import Leash
from .progress import Progress
from .review import Desk, default_home
from .sandbox import Host, Sandbox
from .tasks import Task, task_problems
from .terminal import DefaultTerminal, Terminal

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]*")


class FlowError(ValueError):
    """The flow is wired incorrectly. Raised before anything runs."""


class _Operators:
    def _fragment(self) -> Fragment:
        raise NotImplementedError

    def __rshift__(self, other: Unit | Fragment) -> Fragment:
        if not isinstance(other, _Operators):
            return NotImplemented
        left, right = self._fragment(), other._fragment()
        edge = (left.tail, left.outcome, right.entry)
        return Fragment(left.entry, right.tail, right.outcome, (*left.edges, edge, *right.edges))

    def __mul__(self, other: Unit | Fragment) -> Loop:
        if not isinstance(other, _Operators):
            return NotImplemented
        worker, reviewer = as_unit(self), as_unit(other)
        return Loop(f"{worker.name}+{reviewer.name}", worker, reviewer)


class Unit(_Operators, ABC):
    """Anything that runs and ends with an Outcome. Units are immutable descriptions."""

    name: str
    verb = "done"  # how the progress log describes success

    def _fragment(self) -> Fragment:
        return Fragment(self, self)

    def __sub__(self, outcome: str) -> Fragment:
        if not isinstance(outcome, str):
            return NotImplemented
        return Fragment(self, self, outcome)

    def named(self, name: str) -> Unit:
        """A copy with another name, to use the same definition twice in one flow."""
        return replace(self, name=name)

    def children(self) -> tuple[Unit, ...]:
        return ()

    def walk(self) -> Iterator[Unit]:
        yield self
        for child in self.children():
            yield from child.walk()

    @abstractmethod
    def outcomes(self, *, reviewing: bool = False) -> frozenset[str]:
        """Every status this unit can end with in this position."""

    def check(self, available: frozenset[str], *, isolated: bool) -> frozenset[str]:
        """Verify declared inputs exist on every route; return artifacts produced when done."""
        return frozenset()

    @abstractmethod
    async def execute(self, scope: Scope) -> Outcome: ...

    async def perform(self, scope: Scope) -> Outcome:
        """Execute, reporting progress. Units run each other through this."""
        scope.run.progress.begin(scope.path, self)
        outcome = await self.execute(scope)
        scope.run.progress.end(scope.path, outcome)
        return outcome

    def draw(self, id: str) -> list[str]:
        return [f'{id}["{self.name}"]']


@dataclass(frozen=True)
class Fragment(_Operators):
    """A chain under construction. `outcome` is what the next >> will follow."""

    entry: Unit
    tail: Unit
    outcome: str = DONE
    edges: tuple[tuple[Unit, str, Unit], ...] = ()

    def _fragment(self) -> Fragment:
        return self


def as_unit(value: _Operators) -> Unit:
    """A chain used as one unit becomes a nested flow."""
    if isinstance(value, Unit):
        return value
    return Flow(value, name="-".join(dict.fromkeys(u.name for u in (value.entry, value.tail))))


def check_name(name: str) -> None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise FlowError(f"Invalid name {name!r}: use letters, digits and _ . + -")


@dataclass(frozen=True)
class Loop(Unit):
    """worker * reviewer. Only the reviewer can approve; running out of rounds is `exhausted`."""

    name: str
    worker: Unit
    reviewer: Unit
    max_rounds: int = 5

    def __post_init__(self):
        check_name(self.name)
        if not isinstance(self.max_rounds, int) or self.max_rounds < 1:
            raise FlowError("A loop needs at least one round")
        if REVISE not in self.reviewer.outcomes(reviewing=True):
            raise FlowError(f"{self.reviewer.name!r} can never ask for changes, so it cannot be a reviewer")
        if self.worker.name == self.reviewer.name:
            raise FlowError(f"Both sides of * are named {self.worker.name!r}; rename one with .named()")

    @property
    def verb(self) -> str:
        return self.reviewer.verb if self.reviewer.verb != "done" else "approved"

    def limit(self, rounds: int) -> Loop:
        """Set the maximum rounds of this loop. Nested loops keep their own limit."""
        return replace(self, max_rounds=rounds)

    def children(self):
        return self.worker, self.reviewer

    def outcomes(self, *, reviewing=False):
        return (self.worker.outcomes() | self.reviewer.outcomes(reviewing=True) | {EXHAUSTED}) - {REVISE}

    def check(self, available, *, isolated):
        produced = self.worker.check(available, isolated=isolated)
        return produced | self.reviewer.check(available | produced, isolated=isolated)

    async def execute(self, scope):
        produced: dict[str, Artifact] = {}
        feedback, cause, subject = scope.feedback, scope.cause, scope.subject

        def finish(outcome: Outcome, work: Outcome, **changes) -> Outcome:
            # The worker's conversation is the one worth resuming, not the reviewer's.
            return outcome.model_copy(update={"artifacts": dict(produced), "session": work.session, **changes})

        for number in range(1, self.max_rounds + 1):
            scope.run.progress.round(scope.path, number, self.max_rounds)
            work = await self.worker.perform(
                scope.child(
                    f"{self.worker.name}#{number}",
                    self.worker.name,
                    artifacts={**scope.artifacts, **produced},
                    feedback=feedback,
                    cause=cause,
                    subject=subject,
                    reviewing=False,
                )
            )
            produced |= work.artifacts
            if work.status != DONE:
                return finish(work, work)
            verdict = await self.reviewer.perform(
                scope.child(
                    f"{self.reviewer.name}#{number}",
                    f"{self.reviewer.name}#{number}",  # Each review starts a fresh conversation.
                    artifacts={**scope.artifacts, **produced},
                    feedback="",
                    cause=work.id,
                    subject=work.model_copy(update={"artifacts": dict(produced)}),
                    reviewing=True,
                )
            )
            produced |= verdict.artifacts
            if verdict.status != REVISE:
                return finish(verdict, work, summary=work.summary if verdict.status == DONE else verdict.summary)
            feedback, cause, subject = verdict.feedback, verdict.id, verdict
            scope.run.progress.changes_requested(scope.path, self.reviewer, feedback)
        return finish(
            verdict,
            work,
            status=EXHAUSTED,
            feedback=f"Not approved after {self.max_rounds} rounds. Last feedback:\n{feedback}",
        )

    def draw(self, id):
        a, b = f"{id}_0", f"{id}_1"
        body = [*self.worker.draw(a), *self.reviewer.draw(b), f"{a} --> {b}", f"{b} -. revise .-> {a}"]
        return [f'subgraph {id}["{self.name} (max {self.max_rounds})"]', *body, "end"]


@dataclass(frozen=True)
class Each(Unit):
    """Run body once per task. A task starts when everything it depends on is done."""

    name: str
    body: Unit
    over: str
    concurrency: int = 1
    isolation: Literal["worktree", "shared"] = "worktree"
    model: type[Task] = Task

    def __post_init__(self):
        check_name(self.name)
        if self.concurrency < 1:
            raise FlowError("concurrency must be at least 1")
        if self.isolation not in {"worktree", "shared"}:
            raise FlowError("isolation must be 'worktree' or 'shared'")

    def children(self):
        return (self.body,)

    def outcomes(self, *, reviewing=False):
        return frozenset({DONE, INCOMPLETE, FAILED})

    def check(self, available, *, isolated):
        if self.over not in available:
            raise FlowError(f"{self.name!r} needs {self.over!r}, which is not produced on every route to it")
        self.body.check(available | {"task"}, isolated=isolated or self.isolation == "worktree")
        return frozenset()

    async def execute(self, scope):
        return await scope.run.record(scope, lambda: self._schedule(scope))

    async def _schedule(self, scope: Scope) -> Outcome:
        tasks = TypeAdapter(list[self.model]).validate_python(scope.artifacts[self.over].load())
        if problems := task_problems(tasks):
            return Outcome(status=FAILED, feedback="Invalid task graph:\n" + "\n".join(problems))
        if self.isolation == "worktree":
            # Tasks branch from a commit, so include what earlier steps left uncommitted.
            async with scope.run.locks[scope.workspace]:
                interrupted = scope.run.journal.interrupted(scope.path, scope.cause)
                if interrupted and scope.run.journal.began_inside(scope.path):
                    # Only merges change this worktree while tasks run, so this is half of one.
                    name = f"factory {scope.run.id}: interrupted merge"
                    if await git.set_aside(scope.workspace, name):
                        scope.run.progress.message(f"Undid a half-finished merge; a copy is in git stash: {name}")
                await git.commit_all(scope.workspace, f"factory: before {scope.path}")
        progress = scope.run.progress
        progress.schedule(scope.path, tasks, self.body, self.concurrency)
        by_id = {task.id: task for task in tasks}
        sorter = TopologicalSorter({task.id: task.depends_on for task in tasks})
        sorter.prepare()
        ready: deque[str] = deque()
        results: dict[str, Outcome] = {}
        running: dict[asyncio.Task[Outcome], str] = {}
        try:
            while sorter.is_active():
                ready.extend(sorter.get_ready())
                while ready and len(running) < self.concurrency:
                    id = ready.popleft()
                    needs = {name: results[name] for name in by_id[id].depends_on}
                    if unmet := [name for name, outcome in needs.items() if outcome.status != DONE]:
                        results[id] = Outcome(status=BLOCKED, feedback=f"waiting for {', '.join(unmet)}")
                        progress.task_held(f"{scope.path}[{id}]", unmet)
                        sorter.done(id)
                    else:
                        cause = digest(scope.cause, *(outcome.id for outcome in needs.values()))
                        running[asyncio.create_task(self._one(scope, by_id[id], cause))] = id
                if running:
                    finished, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                    for item in finished:
                        id = running.pop(item)
                        results[id] = item.result()
                        progress.end(f"{scope.path}[{id}]", results[id])
                        sorter.done(id)
        finally:
            for item in running:
                item.cancel()
            await asyncio.gather(*running, return_exceptions=True)
        lines = [f"{id}: {o.status}" + (f" ({o.feedback})" if o.status != DONE else "") for id, o in results.items()]
        complete = all(outcome.status == DONE for outcome in results.values())
        return Outcome(status=DONE if complete else INCOMPLETE, feedback="" if complete else "\n".join(lines))

    async def _one(self, scope: Scope, task: Task, cause: str) -> Outcome:
        run, path = scope.run, f"{scope.path}[{task.id}]"
        run.progress.task_started(path)
        scope = replace(
            scope,
            path=path,
            session=f"{scope.session}[{task.id}]",
            cause=cause,
            feedback="",
            subject=None,
            artifacts={**scope.artifacts, "task": Artifact(kind="value", value=task.model_dump(mode="json"))},
        )
        if self.isolation == "worktree":
            worktree = run.directory / "worktrees" / slug(path)
            async with run.locks[scope.workspace]:
                await git.add_worktree(scope.workspace, worktree, f"factory/{run.id}/{slug(path)}")
            scope = replace(scope, workspace=worktree, target=scope.workspace)
        return await self.body.perform(scope.child(self.body.name, self.body.name))

    def draw(self, id):
        return [f'subgraph {id}["each task in {self.over}"]', *self.body.draw(f"{id}_0"), "end"]


def each(
    body: Unit | Fragment,
    *,
    over: str,
    concurrency: int = 1,
    isolation: Literal["worktree", "shared"] = "worktree",
    model: type[Task] = Task,
    name: str | None = None,
) -> Each:
    """Run body for every task in artifact `over`; it receives the task as input "task"."""
    return Each(name or over, as_unit(body), over, concurrency, isolation, model)


@dataclass(frozen=True)
class RunResult:
    run_id: str
    status: str
    feedback: str
    artifacts: Mapping[str, Artifact]
    directory: Path
    workspace: Path
    branch: str | None
    cost_usd: float  # of the turns whose price is known
    tokens: int = 0


@dataclass(frozen=True, init=False)
class Flow(Unit):
    """Connected expressions, validated as a whole. A flow is itself a unit."""

    name: str
    entry: Unit
    units: Mapping[str, Unit]
    edges: Mapping[tuple[str, str], str]
    max_visits: int
    sandbox: Sandbox | None  # default for everything in the flow when it is the one being run

    def __init__(
        self, *expressions: Unit | Fragment, name: str = "flow", max_visits: int = 10, sandbox: Sandbox | None = None
    ):
        if not expressions:
            raise FlowError("A flow needs at least one expression")
        check_name(name)
        units: dict[str, Unit] = {}
        edges: dict[tuple[str, str], str] = {}
        for expression in expressions:
            if not isinstance(expression, _Operators):
                raise FlowError(f"Not a flow expression: {expression!r}")
            fragment = expression._fragment()
            if fragment.outcome != DONE:
                raise FlowError(f"{fragment.tail.name} - {fragment.outcome!r} has no target")
            for unit in (fragment.entry, *(u for a, _, b in fragment.edges for u in (a, b)), fragment.tail):
                if units.setdefault(unit.name, unit) != unit:
                    raise FlowError(f"Two different units are named {unit.name!r}; rename one with .named()")
            for source, outcome, target in fragment.edges:
                possible = source.outcomes()
                if outcome not in possible:
                    raise FlowError(f"{source.name!r} never ends with {outcome!r}; expected {sorted(possible)}")
                if edges.setdefault((source.name, outcome), target.name) != target.name:
                    raise FlowError(f"{source.name!r} has two targets for {outcome!r}")
        entry = expressions[0]._fragment().entry
        fields = {
            "name": name,
            "entry": entry,
            "units": units,
            "edges": edges,
            "max_visits": max_visits,
            "sandbox": sandbox,
        }
        for key, value in fields.items():
            object.__setattr__(self, key, value)
        reached, queue = {entry.name}, [entry.name]
        while queue:
            current = queue.pop()
            for (source, _), target in edges.items():
                if source == current and target not in reached:
                    reached.add(target)
                    queue.append(target)
        if lost := sorted(set(units) - reached):
            raise FlowError(f"Not reachable from {entry.name!r}: {', '.join(lost)}")

    def named(self, name):
        check_name(name)
        copy = object.__new__(Flow)
        for key, value in {**vars(self), "name": name}.items():
            object.__setattr__(copy, key, value)
        return copy

    def children(self):
        return tuple(self.units.values())

    def outcomes(self, *, reviewing=False):
        ends = {
            outcome
            for name, unit in self.units.items()
            for outcome in unit.outcomes(reviewing=reviewing)
            if (name, outcome) not in self.edges
        }
        return frozenset(ends | {EXHAUSTED} if self._cyclic() else ends)

    def _cyclic(self) -> bool:
        return any(self._reaches(target, source) for (source, _), target in self.edges.items())

    def _reaches(self, start: str, goal: str) -> bool:
        seen, queue = set(), [start]
        while queue:
            current = queue.pop()
            if current == goal:
                return True
            if current not in seen:
                seen.add(current)
                queue += [target for (source, _), target in self.edges.items() if source == current]
        return False

    def check(self, available, *, isolated):
        # Start optimistic and shrink: an artifact counts only if every route provides it.
        everything = available | {name for unit in self.walk() for name in getattr(unit, "outputs", {})}
        incoming = {name: everything for name in self.units} | {self.entry.name: available}
        produced = {
            name: frozenset(n for part in unit.walk() for n in getattr(part, "outputs", {}))
            for name, unit in self.units.items()
        }
        changed = True
        while changed:
            changed = False
            for (source, outcome), target in self.edges.items():
                arriving = incoming[source] | (produced[source] if outcome == DONE else frozenset())
                if not incoming[target] <= arriving:
                    incoming[target] &= arriving
                    changed = True
        results = {name: unit.check(incoming[name], isolated=isolated) for name, unit in self.units.items()}
        ends = [incoming[n] | results[n] for n in self.units if (n, DONE) not in self.edges]
        return frozenset.intersection(*ends) - available if ends else frozenset()

    async def execute(self, scope):
        produced: dict[str, Artifact] = {}
        visits: Counter[str] = Counter()
        unit, feedback, cause, subject = self.entry, scope.feedback, scope.cause, scope.subject
        session = None
        while True:
            visits[unit.name] += 1
            count = visits[unit.name]
            outcome = await unit.perform(
                scope.child(
                    unit.name if count == 1 else f"{unit.name}~{count}",
                    unit.name,
                    artifacts={**scope.artifacts, **produced},
                    feedback=feedback,
                    cause=cause,
                    subject=subject,
                )
            )
            produced |= outcome.artifacts
            session = outcome.session or session
            outcome = outcome.model_copy(update={"artifacts": dict(produced), "session": session})
            target = self.edges.get((unit.name, outcome.status))
            if target is None:
                return outcome
            if visits[target] >= self.max_visits:
                text = f"{target} was reached more than {self.max_visits} times. {outcome.feedback}"
                return outcome.model_copy(update={"status": EXHAUSTED, "feedback": text})
            unit, cause, subject = self.units[target], outcome.id, outcome
            feedback = "" if outcome.status == DONE else outcome.feedback

    def draw(self, id):
        return [f'subgraph {id}["{self.name}"]', *self._graph(id), "end"]

    def _graph(self, prefix: str) -> list[str]:
        ids = {name: f"{prefix}_{index}" for index, name in enumerate(self.units)}
        lines = [line for name, unit in self.units.items() for line in unit.draw(ids[name])]
        for (source, outcome), target in self.edges.items():
            arrow = "-->" if outcome == DONE else f"-->|{outcome}|"
            lines.append(f"{ids[source]} {arrow} {ids[target]}")
        return lines

    def to_mermaid(self) -> str:
        return "\n".join(["flowchart LR", *(f"    {line}" for line in self._graph("n"))]) + "\n"

    def _unpriced(self) -> list[str]:
        """Steps whose harness can have a price but has none."""
        return [
            unit.name
            for unit in self.walk()
            if hasattr(getattr(unit, "harness", None), "price")
            and unit.harness.price is None
            and not getattr(unit.harness, "reports_dollars", False)
        ]

    def validate(self, inputs: Mapping[str, Any] | tuple[str, ...] = ()) -> dict[str, Any]:
        """Check wiring and artifacts without running. Returns the declared outputs by name."""
        specs: dict[str, Any] = {}
        for unit in self.walk():
            for name, spec in getattr(unit, "outputs", {}).items():
                if specs.setdefault(name, spec) != spec:
                    raise FlowError(f"Artifact {name!r} is declared with two different files")
        self.check(frozenset(inputs), isolated=False)
        return specs

    async def run(
        self,
        inputs: Mapping[str, Any] | None = None,
        *,
        workspace: str | Path = ".",
        run_id: str | None = None,
        isolate: bool = True,
        budget_usd: float | None = None,
        budget_tokens: int | None = None,
        sandbox: Sandbox | None = None,
        terminal: Terminal | None = None,
        home: str | Path | None = None,
        progress: bool = True,
        permissions: Permissions = "safe",
    ) -> RunResult:
        """Run, or resume when run_id exists.

        With isolate, work happens on branch factory/<run_id>/main in a separate
        worktree and your checkout is never touched. Artifacts, worktrees and the
        journal live in <home>/runs/<run_id>. `sandbox` applies to every agent and
        command that does not set its own. `progress` shows the run on stderr; without
        it, only requests that wait for a person are printed. Budgets stop new agent turns
        once the run has spent that many dollars or tokens; only turns of a known price count
        towards dollars. `permissions` is what agents may do without asking: "safe" is what
        the recipe allows, "auto" lets each agent's own automatic review decide about the rest,
        and "unsafe" skips every check. It may differ when a run is resumed.
        """
        if permissions not in PERMISSIONS:
            raise FlowError(f"permissions must be one of {', '.join(PERMISSIONS)}, not {permissions!r}")
        home = Path(home).expanduser().resolve() if home else default_home().resolve()
        run_id = run_id or uuid4().hex[:8]
        check_name(run_id)
        directory, source = home / "runs" / run_id, Path(workspace).resolve()
        if not isolate and any(isinstance(u, Each) and u.isolation == "worktree" for u in self.walk()):
            raise FlowError("each(isolation='worktree') needs a git repository and isolate=True")
        known = (directory / "journal.jsonl").exists()
        if not known:
            self.validate(inputs or {})
            if isolate:
                await git.require_root(source)
        sandbox = sandbox or self.sandbox
        if any(isinstance(unit, Flow) and unit is not self and unit.sandbox for unit in self.walk()):
            raise FlowError("Only the flow being run can set a sandbox; set it on the steps instead")
        boxes = [sandbox or Host()]
        for unit in self.walk():
            box = getattr(unit, "sandbox", None)
            if box is not None and box not in boxes:
                boxes.append(box)
        for box in boxes:
            await box.check()
        if permissions == "unsafe" and any(isinstance(box, Host) for box in boxes):
            print(
                "Note: unsafe permissions without a sandbox: agents can run any command on this machine as you.",
                file=sys.stderr,
            )
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)  # Holds prompts and tool output.
        journal = Journal(directory)
        try:
            # Limits may change between attempts; the shape of the graph may not.
            shape = digest(re.sub(r"\(max \d+\)", "", self.to_mermaid()))
            if journal.start is None:
                if isolate and await git.is_dirty(source):
                    print(f"Note: uncommitted changes in {source} are not part of this run.", file=sys.stderr)
                journal.emit(
                    "run_start",
                    flow=self.name,
                    shape=shape,
                    inputs=dict(inputs or {}),
                    source=str(source),
                    isolate=isolate,
                    base=await git.head(source) if isolate else None,
                )
            start = journal.start
            if start["shape"] != shape:
                raise FlowError(f"Run {run_id} was started with a different flow")
            if inputs is not None and dict(inputs) != start["inputs"]:
                raise FlowError(f"Run {run_id} was started with different inputs")
            if (str(source), isolate) != (start["source"], start["isolate"]):
                raise FlowError(f"Run {run_id} was started with a different workspace")
            specs = self.validate(start["inputs"])
            # Agents of a crashed attempt must be gone before anything touches their files.
            await Leash(directory / "agents.lock").wait_for_others()
            git.run_lock.set(directory / "agents.lock")
            if isolate:
                await git.unlock_branches(source, f"factory/{run_id}")
            for box in boxes:
                await box.stop_run(digest(str(directory)))
            branch = f"factory/{run_id}/main" if isolate else None
            tree = directory / "worktrees" / "main" if isolate else source
            if isolate:
                await git.add_worktree(source, tree, branch)
            view = Progress(
                self, run_id, budget_usd=budget_usd, budget_tokens=budget_tokens, on=progress, directory=directory
            )
            view.spent, view.tokens, view.unpriced = journal.spent, journal.tokens, journal.unpriced
            if budget_usd is not None and (unpriced := self._unpriced()):
                print(
                    f"Note: {', '.join(unpriced)} report tokens, not dollars, and do not count towards the"
                    " dollar budget. Give the harness a price=(input, output) per million tokens, or a token budget.",
                    file=sys.stderr,
                )
            desk = Desk(home, directory / "reviews", terminal or DefaultTerminal, view)
            values = {name: Artifact(kind="value", value=value) for name, value in start["inputs"].items()}
            run = Run(
                run_id,
                directory,
                journal,
                desk,
                view,
                budget_usd=budget_usd,
                budget_tokens=budget_tokens,
                specs=specs,
                sandbox=sandbox,
                repository=await git.common_dir(tree) if isolate else None,
                permissions=permissions,
            )
            async with view:
                try:
                    outcome = await self.execute(Scope(run, tree, base=start["base"], artifacts=values, cause="start"))
                except RunStopped as exc:
                    outcome = Outcome(status=exc.status, feedback=str(exc))
                if isolate and outcome.status == DONE:
                    await git.commit_all(tree, f"factory: finish {run_id}")
                journal.emit("run_end", status=outcome.status, feedback=outcome.feedback)
                view.finished(outcome)
                run.activity.close()
            return RunResult(
                run_id,
                outcome.status,
                outcome.feedback,
                outcome.artifacts,
                directory,
                tree,
                branch,
                journal.spent,
                journal.tokens,
            )
        finally:
            journal.close()
