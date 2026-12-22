"""Leaf units: an agent, a check, a person, and integration of a task's branch."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from . import git
from .activity import Kind
from .dsl import FlowError, Unit, check_name
from .engine import Run, Scope
from .harness import Harness, Reply, Turn
from .models import BLOCKED, DONE, FAILED, REVISE, Artifact, Outcome, Session, TransientError, slug
from .review import Request
from .sandbox import Host, Launcher, Sandbox
from .status import Chat
from .tasks import (
    GENERATED,
    MarkdownTasks,
    Task,
    describe_task_directory,
    read_task_directory,
    render_tasks_index,
    task_problems,
)

RETRY_DELAYS = (10, 60, 180)  # seconds
INTERRUPTED = (
    "Your earlier work on this step was interrupted. Files may be half-written, and actions may have happened"
    " without you seeing the result. Check the current state first, with git status and git diff if available. Keep what is good, repair or redo the rest, and finish the step."
    " The instructions were:"
)


@dataclass(frozen=True)
class JsonFile:
    """A structured output that must match `type` and pass `check`, which returns problems.

    The file is JSON, unless `parse` turns its text into data (raising ValueError with
    one problem per line); then `format` tells the agent how to write it.
    """

    path: str
    type: Any = Any
    check: Callable[[Any], list[str]] | None = None
    parse: Callable[[str], Any] | None = None
    format: str | None = None

    def read(self, text: str) -> tuple[Any, list[str]]:
        """The data, as JSON-compatible values, and what is wrong with it."""
        try:
            data = self.parse(text) if self.parse else json.loads(text)
            value = TypeAdapter(self.type).validate_python(data)
        except json.JSONDecodeError as exc:
            return None, [f"document: invalid JSON: {exc}"]
        except ValidationError as exc:
            return None, [f"{'.'.join(map(str, e['loc'])) or 'document'}: {e['msg']}" for e in exc.errors()]
        except ValueError as exc:
            return None, str(exc).splitlines()
        return data, (self.check(value) if self.check else [])

    def problems(self, text: str) -> list[str]:
        return self.read(text)[1]

    def describe(self) -> str:
        return f"{self.path}, {self.format or 'JSON matching ' + json.dumps(TypeAdapter(self.type).json_schema())}"


@dataclass(frozen=True)
class TaskDirectory:
    """A directory of `task-<id>.md` files and a generated `tasks.md` topological index."""

    path: str
    model: type[Task] = Task

    def read(self, directory: Path) -> tuple[Any, list[str]]:
        try:
            return read_task_directory(directory, self.model), []
        except ValueError as exc:
            return None, str(exc).splitlines()

    def describe(self) -> str:
        return describe_task_directory(self.path, self.model)


OutputSpec = str | JsonFile | TaskDirectory


def TaskFile(path: str, model: type[Task] = Task) -> JsonFile | TaskDirectory:
    """A list of tasks with unique ids, known dependencies and no cycles.

    A path ending in .md is a Markdown task list; a path without .json or .md
    (such as "tasks" or "tasks/") is a directory of `task-<id>.md` files with a
    generated topologically sorted `tasks.md` index.
    """
    cleaned = path.rstrip("/")
    if cleaned.endswith(".json"):
        return JsonFile(cleaned, list[model], task_problems)
    if cleaned.endswith(".md"):
        reader = MarkdownTasks(model)
        return JsonFile(cleaned, list[model], task_problems, parse=reader, format=reader.describe())
    return TaskDirectory(cleaned, model)


def _copy_synced(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    with target.open("rb") as copy:
        os.fsync(copy.fileno())  # The journal will say that this exists.


def _collect(run: Run, scope: Scope, outputs: Mapping[str, OutputSpec]) -> tuple[dict[str, Artifact], list[str]]:
    """Validate and snapshot files, so later edits cannot change what was reviewed."""
    artifacts, problems = {}, []
    workspace_root = scope.workspace.resolve()
    for name, spec in outputs.items():
        relative = spec.path if isinstance(spec, (JsonFile, TaskDirectory)) else spec
        source = scope.workspace / relative
        # A link could point at a host file that the sandbox itself cannot read.
        if not source.resolve().is_relative_to(workspace_root):
            problems.append(f"{relative}: must be a real file inside the workspace")
            continue
        target = run.artifacts / slug(scope.path, scope.cause) / relative
        if isinstance(spec, TaskDirectory):
            if not source.is_dir():
                problems.append(f"{relative}: directory was not created")
                continue
            escaped = [e.name for e in sorted(source.iterdir()) if not e.resolve().is_relative_to(workspace_root)]
            if escaped:
                problems.append(f"{relative}: {', '.join(escaped)} must stay inside the workspace")
                continue
            data, found = spec.read(source)
            if found:
                problems += [f"{relative}: {problem}" for problem in found]
                continue
            (source / "tasks.md").write_text(render_tasks_index(data), encoding="utf-8")
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
            for item in [source / "tasks.md", *sorted(source.glob("task-*.md"))]:
                _copy_synced(item, target / item.name)
            artifacts[name] = Artifact(kind="json", value=data, path=str(target), source=str(source))
            continue
        if not source.is_file():
            problems.append(f"{relative}: file was not created")
            continue
        data = None
        if isinstance(spec, JsonFile):
            data, found = spec.read(source.read_text(encoding="utf-8"))
            if found:
                problems += [f"{relative}: {problem}" for problem in found]
                continue
        _copy_synced(source, target)
        kind = "json" if isinstance(spec, JsonFile) else "file"
        # A parsed file keeps its data too: the snapshot is for people, the value for the flow.
        value = data if isinstance(spec, JsonFile) and spec.parse else None
        artifacts[name] = Artifact(kind=kind, value=value, path=str(target), source=str(source))
    return artifacts, problems


def _clear_earlier_plans(scope: Scope, outputs: Mapping[str, OutputSpec]) -> None:
    """Task files that an earlier run left (and probably committed) would join the new plan."""
    current = {artifact.source for artifact in scope.artifacts.values()}
    for spec in outputs.values():
        if not isinstance(spec, TaskDirectory):
            continue
        folder = scope.workspace / spec.path
        index = folder / "tasks.md"
        if str(folder) in current or not folder.resolve().is_relative_to(scope.workspace.resolve()):
            continue
        # Without our index, somebody else wrote these files.
        if index.is_file() and index.read_text(encoding="utf-8", errors="replace").startswith(GENERATED):
            for file in [*folder.glob("task-*.md"), index]:
                file.unlink()


def _need(unit: Unit, inputs: Sequence[str], available: frozenset[str]) -> None:
    if missing := [name for name in inputs if name not in available]:
        raise FlowError(f"{unit.name!r} needs {', '.join(missing)}, which is not produced on every route to it")


def _for_person(launcher: Launcher, command: list[str] | None) -> tuple[list[str] | None, list[str] | None]:
    """Wrap an interactive command, with the command that cleans up after it.

    The name is fixed per conversation, so reopening a chat replaces an abandoned one.
    """
    if command is None:
        return None, None
    name = f"mickro-factory-chat-{launcher.room.run[:8]}-{launcher.room.home.name[-8:]}"
    wrapped = launcher.sandbox.wrap(command, launcher.room, name=name, agent=True, interactive=True)
    return wrapped, launcher.sandbox.stop(name)


@dataclass(frozen=True)
class Step(Unit):
    """One agent turn in a harness. Declared outputs are verified before it counts as done."""

    name: str
    harness: Harness
    prompt: str
    inputs: Sequence[str] = ()
    outputs: Mapping[str, OutputSpec] = field(default_factory=dict)
    routes: Sequence[str] = ()  # extra outcomes the agent may choose, for `step - "name" >> ...`
    interactive: bool = False  # work with a person in a terminal window
    session: Literal["resume", "fresh"] = "resume"
    repairs: int = 2  # extra turns to fix missing or invalid outputs
    timeout: float | None = 3600
    sandbox: Sandbox | None = None  # default: the sandbox given to run()

    def __post_init__(self):
        check_name(self.name)
        if not isinstance(self.prompt, str):
            raise FlowError(f"{self.name!r}: prompt must be text; use PromptTemplate(...).fill(...)")
        for field_name in ("inputs", "routes"):
            if isinstance(getattr(self, field_name), str):
                raise FlowError(f"{field_name} must be a list of names")
        for spec in self.outputs.values():
            path = PurePosixPath(spec.path if isinstance(spec, (JsonFile, TaskDirectory)) else spec)
            if path.is_absolute() or ".." in path.parts:
                raise FlowError(f"Output {path} must stay inside the workspace")

    def _choices(self, reviewing: bool) -> tuple[str, ...]:
        return tuple(dict.fromkeys((DONE, *([REVISE] if reviewing else []), BLOCKED, *self.routes)))

    def outcomes(self, *, reviewing=False):
        return frozenset((*self._choices(reviewing), FAILED))

    def check(self, available, *, isolated):
        _need(self, self.inputs, available)
        return frozenset(self.outputs)

    async def execute(self, scope):
        return await scope.run.record(scope, lambda: self._work(scope))

    async def _prompt(self, scope: Scope, resume: bool) -> str:
        parts = []
        if not (resume and scope.feedback):
            parts.append(self.prompt)
        if scope.feedback:
            parts.append(f"## Feedback to address\n{scope.feedback}")
        if scope.reviewing and scope.subject:
            base = await scope.diff_base()
            where = f"\nCompare with commit {base}; also check untracked files." if base else ""
            parts.append(f"## Work under review\n{scope.subject.summary or 'See the workspace.'}{where}")
        if not isinstance(self.sandbox or scope.run.sandbox, Host):
            parts.append(
                "You are in a sandbox. Git is read-only: leave changes uncommitted, they are committed for you."
            )
        if self.inputs:
            lines = []
            for name in self.inputs:
                artifact = scope.artifacts[name]
                inline = artifact.value if isinstance(artifact.value, str) else json.dumps(artifact.value, indent=2)
                where = (
                    f"Read {artifact.path}/tasks.md and the task-*.md files in {artifact.path}"
                    if artifact.path and Path(artifact.path).is_dir()
                    else f"Read {artifact.path}"
                )
                lines.append(f"### {name}\n{inline if artifact.kind == 'value' else where}")
            parts.append("## Inputs\n" + "\n\n".join(lines))
        if self.outputs:
            lines = []
            for spec in self.outputs.values():
                lines.append(f"- {spec.describe() if isinstance(spec, (JsonFile, TaskDirectory)) else spec}")
            parts.append("## Files to write, relative to the working directory\n" + "\n".join(lines))
        criteria = scope.run.progress.criteria(scope.path) if "task" in self.inputs else []
        if criteria and not scope.reviewing and not self.interactive:
            numbered = "\n".join(f"{number}. {item}" for number, item in enumerate(criteria, 1))
            parts.append(
                "## Report progress\n"
                "A person follows this task. As you work, say these on a line of their own in a message:\n"
                "- `PROGRESS: <what is done, what is next>` after each significant step;\n"
                "- `PROGRESS [x] <number>: <how you verified it>` once an acceptance criterion is met, or"
                " `PROGRESS [ ] <number>: <why>` if it turns out that it is not.\n"
                "They are copied to the task's progress file for you; do not write progress to files.\n"
                f"The acceptance criteria:\n{numbered}"
            )
        if self.interactive:
            parts.append(
                "You are talking with a person. When the work is finished, tell them to type /exit to continue."
            )
            return "\n\n".join(parts)
        meaning = {
            DONE: "the work is acceptable" if scope.reviewing else "the work is complete",
            REVISE: "changes are needed; say exactly which in feedback",
            BLOCKED: "you cannot continue without outside help; explain in feedback",
        }
        choices = self._choices(scope.reviewing)
        parts.append(
            "## Finish with a status\n" + "\n".join(f"- {c}: {meaning.get(c, 'as described')}" for c in choices)
        )
        return "\n\n".join(parts)

    async def _work(self, scope: Scope) -> Outcome:
        run = scope.run
        key = scope.path if self.session == "fresh" else scope.session
        unfinished = run.journal.unfinished_session(scope.path, scope.cause)
        resume = unfinished is not None or key in run.sessions
        if self.interactive and unfinished and not run.journal.times(scope.path, scope.cause):
            # The open request, if any, continues the conversation; without one it never began.
            resume = key in run.sessions
        session_id = unfinished or run.sessions.get(key) or str(uuid4())
        if not resume and not scope.feedback and not run.journal.interrupted(scope.path, scope.cause):
            _clear_earlier_plans(scope, self.outputs)
        # Saved before the agent starts, so that a crash does not lose the conversation.
        run.journal.emit("session", path=scope.path, cause=scope.cause, id=session_id)
        prompt = await self._prompt(scope, resume and unfinished is None)
        if unfinished or run.journal.interrupted(scope.path, scope.cause):
            prompt = f"{INTERRUPTED}\n\n{prompt}"
        feedback = scope.feedback
        launcher = scope.launcher(self.sandbox, key, agent=True)
        attached = False

        def report(kind: Kind, text: str) -> None:
            nonlocal attached
            attached = attached or self._attach(scope, turn)  # some tools name the conversation once it has begun
            if kind == "text" and not scope.reviewing:
                run.progress.reported(scope.path, text)
            run.report(scope, kind, text)

        for attempt in range(self.repairs + 1):
            run.check_budget()
            turn = Turn(
                step=self.name,
                prompt=prompt,
                cwd=scope.workspace,
                session_id=session_id,
                resume=resume,
                outcomes=self._choices(scope.reviewing),
                launcher=launcher,
                readable=(run.artifacts,),
                inputs={name: scope.artifacts[name].load() for name in self.inputs},
                feedback=feedback,
                timeout=self.timeout,
                report=report,
                permissions=run.permissions,
            )
            attached = self._attach(scope, turn)
            run.report(scope, "prompt", feedback or self.prompt)
            reply = await (self._converse(scope, turn, attempt) if self.interactive else self._run(scope, turn))
            self._attach(scope, turn)
            run.spend(scope, reply.cost_usd, reply.tokens_in + reply.tokens_out)
            if reply.status not in (*turn.outcomes, FAILED):
                raise ValueError(f"{self.name} returned unknown status {reply.status!r}")
            artifacts, problems = _collect(run, scope, self.outputs) if reply.status == DONE else ({}, [])
            if not problems:
                chat, stop = _for_person(launcher, self.harness.chat_command(turn))
                session = Session(id=session_id, key=key, cwd=str(scope.workspace), chat=chat, stop=stop)
                return Outcome(
                    status=reply.status,
                    feedback=reply.feedback,
                    summary=reply.summary,
                    artifacts=artifacts,
                    session=None if reply.status == FAILED else session,
                )
            resume = True
            feedback = "The required outputs are not valid yet:\n" + "\n".join(f"- {p}" for p in problems)
            prompt = f"{feedback}\nFix them, then finish again."
        return Outcome(status=FAILED, feedback=feedback)

    def _attach(self, scope: Scope, turn: Turn) -> bool:
        """Publish which conversation this is, by the id its own tool uses; whether that is known yet."""
        find = getattr(self.harness, "conversation", None)
        id = find(turn) if find else turn.session_id
        if id:
            command, stop = _for_person(turn.launcher, self.harness.chat_command(turn))
            chat = Chat(cwd=str(turn.cwd), command=command, stop=stop) if command else None
            scope.run.progress.session(scope.path, id, chat)
        return bool(id)

    async def _run(self, scope: Scope, turn: Turn) -> Reply:
        """One turn, continued in the same conversation after network or service problems."""
        for delay in (*RETRY_DELAYS, None):
            try:
                return await self.harness.run(turn)
            except TransientError as exc:
                if delay is None:
                    raise
                scope.run.progress.retrying(scope.path, str(exc), delay)
                scope.run.report(scope, "note", f"{exc}\nTrying again in {delay} seconds.")
                await asyncio.sleep(delay)
            prompt = turn.prompt if turn.prompt.startswith(INTERRUPTED) else f"{INTERRUPTED}\n\n{turn.prompt}"
            turn = replace(turn, resume=True, prompt=prompt)
        raise AssertionError("unreachable")

    async def _converse(self, scope: Scope, turn: Turn, attempt: int) -> Reply:
        start, stop = _for_person(turn.launcher, self.harness.start_command(turn))
        chat, _ = _for_person(turn.launcher, self.harness.chat_command(turn))
        decision = await scope.run.desk.ask(
            Request(
                run_id=scope.run.id,
                path=scope.path,
                cause=f"{scope.cause}:{scope.run.journal.times(scope.path, scope.cause)}:{attempt}",
                kind="interactive",
                instructions="The conversation ended before the result was written. Continue it, or accept as is.",
                context=turn.feedback,
                workspace=str(scope.workspace),
                files={
                    name: str(scope.workspace / (spec.path if isinstance(spec, (JsonFile, TaskDirectory)) else spec))
                    for name, spec in self.outputs.items()
                },
                start=start,
                chat=chat,
                stop=stop,
            )
        )
        return Reply(decision.status, feedback=decision.feedback)


@dataclass(frozen=True)
class CheckInputs:
    workspace: Path
    artifacts: Mapping[str, Any]


@dataclass(frozen=True)
class Check(Unit):
    """A deterministic reviewer: a shell command, or a function returning a list of problems.

    Commands run in the sandbox, without credentials. Functions are your code and run here.
    """

    verb = "passed"

    name: str
    test: str | Callable[[CheckInputs], Any]
    inputs: Sequence[str] = ()
    timeout: float | None = 900
    sandbox: Sandbox | None = None

    def __post_init__(self):
        check_name(self.name)
        if self.sandbox is not None and not isinstance(self.test, str):
            raise FlowError("Only a command can be sandboxed; a function runs in this process")

    def outcomes(self, *, reviewing=False):
        return frozenset({DONE, REVISE, FAILED})

    def check(self, available, *, isolated):
        _need(self, self.inputs, available)
        return frozenset()

    async def execute(self, scope):
        return await scope.run.record(scope, lambda: self._work(scope))

    async def _work(self, scope: Scope) -> Outcome:
        if isinstance(self.test, str):
            return await run_command(
                self.test, scope.launcher(self.sandbox, scope.path), self.timeout, partial(scope.run.report, scope)
            )
        loaded = {name: scope.artifacts[name].load() for name in self.inputs}
        problems = self.test(CheckInputs(scope.workspace, loaded))
        if inspect.isawaitable(problems):
            problems = await problems
        if not isinstance(problems, list):
            raise TypeError(f"{self.name} must return a list of problems, empty when it passes")
        return Outcome(status=REVISE if problems else DONE, feedback="\n".join(map(str, problems)))


async def run_command(
    command: str, launcher: Launcher, timeout: float | None, report: Callable[[Kind, str], None]
) -> Outcome:
    report("tool", command)
    try:
        result = await launcher.run(
            ["/bin/sh", "-c", command], timeout=timeout, on_line=lambda line, _: report("output", line)
        )
    except TimeoutError:
        return Outcome(status=REVISE, feedback=f"`{command}` did not finish within {timeout} seconds")
    if result.code == 0:
        return Outcome(status=DONE)
    output = (result.stdout + result.stderr).strip()[-6000:]
    # The command (126, 127) or container (125) could not run; no revision of the work fixes that.
    status = FAILED if result.code in {125, 126, 127} else REVISE
    return Outcome(status=status, feedback=f"`{command}` exited with {result.code}:\n{output}")


@dataclass(frozen=True)
class Human(Unit):
    """A person decides in a terminal window, and can chat with the agent whose work it is."""

    verb = "approved"

    name: str
    instructions: str = ""

    def __post_init__(self):
        check_name(self.name)

    def outcomes(self, *, reviewing=False):
        return frozenset({DONE, REVISE, BLOCKED, FAILED})

    async def execute(self, scope):
        return await scope.run.record(scope, lambda: self._work(scope))

    async def _work(self, scope: Scope) -> Outcome:
        subject = scope.subject or Outcome(status=DONE)
        session = subject.session
        # Show the live files: the chat may improve them before they are approved.
        files = {name: a.source for name, a in subject.artifacts.items() if a.source}
        decision = await scope.run.desk.ask(
            Request(
                run_id=scope.run.id,
                path=scope.path,
                cause=f"{scope.cause}:{scope.run.journal.times(scope.path, scope.cause)}",
                kind="review",
                instructions=self.instructions,
                context="\n\n".join(filter(None, (subject.summary, scope.feedback))),
                workspace=str(scope.workspace),
                base=await scope.diff_base(),
                files=files,
                chat=session.chat if session else None,
                chat_cwd=session.cwd if session else None,
                stop=session.stop if session else None,
            )
        )
        artifacts = {}
        if decision.status == DONE:
            outputs = {name: scope.run.specs[name] for name in files}
            artifacts, problems = _collect(scope.run, scope, outputs)
            if problems:
                return Outcome(status=REVISE, feedback="Edited during review, now invalid:\n" + "\n".join(problems))
        return Outcome(status=decision.status, feedback=decision.feedback, artifacts=artifacts)

    def draw(self, id):
        return [f'{id}(["{self.name}"])']


@dataclass(frozen=True)
class Pass(Unit):
    """A placeholder that does nothing and is done: a step your environment fills in later.

    `note` says what belongs here, such as "deploy to staging". Replace it with a Step,
    a Check or a nested Flow; the wiring around it stays the same.
    """

    verb = "skipped (placeholder)"

    name: str
    note: str = ""

    def __post_init__(self):
        check_name(self.name)

    def outcomes(self, *, reviewing=False):
        return frozenset({DONE})

    async def execute(self, scope):
        if self.note:
            scope.run.report(scope, "note", f"Placeholder, nothing ran: {self.note}")
        return Outcome(status=DONE)

    def draw(self, id):
        return [f'{id}[/"{self.name} (placeholder)"/]']


@dataclass(frozen=True)
class Merge(Unit):
    """Bring a task's branch into the integration branch, one task at a time.

    Newer integration work is merged into the task first, so conflicts are fixed in
    the task's worktree. Use it as a reviewer (`Build * Merge()`) to have the agent
    fix conflicts, and failures of `verify` on the combined code.
    """

    verb = "merged"

    name: str = "merge"
    verify: str | None = None
    timeout: float | None = 900
    sandbox: Sandbox | None = None

    def __post_init__(self):
        check_name(self.name)

    def outcomes(self, *, reviewing=False):
        return frozenset({DONE, REVISE, FAILED})

    def check(self, available, *, isolated):
        if not isolated:
            raise FlowError(f"{self.name!r} only works inside each(..., isolation='worktree')")
        return frozenset()

    async def execute(self, scope):
        return await scope.run.record(scope, lambda: self._work(scope))

    async def _work(self, scope: Scope) -> Outcome:
        work, target = scope.workspace, scope.target
        async with scope.run.locks[target]:
            if files := await git.unresolved(work):
                return self._conflict(files)
            try:
                await git.commit_all(work, f"factory: {scope.path}")
            except git.NestedRepository as exc:
                return Outcome(status=REVISE, feedback=str(exc))
            latest = await git.head(target)
            if not await git.contains(work, latest) and (files := await git.merge(work, latest)):
                return self._conflict(files)
            if self.verify:
                launcher = scope.launcher(self.sandbox, scope.path)
                outcome = await run_command(self.verify, launcher, self.timeout, partial(scope.run.report, scope))
                if outcome.status != DONE:
                    return outcome
                await git.commit_all(work, f"factory: {scope.path} verify")
            await git.fast_forward(target, await git.head(work))
        return Outcome(status=DONE)

    @staticmethod
    def _conflict(files: list[str]) -> Outcome:
        text = "Merging other finished tasks caused conflicts. Resolve the conflict markers in:\n"
        return Outcome(status=REVISE, feedback=text + "\n".join(files))
