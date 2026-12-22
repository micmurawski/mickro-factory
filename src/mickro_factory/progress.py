"""Shows a run in the terminal: a permanent log, with the current state redrawn below it.

The engine reports what happens; nothing here affects the run. Without an interactive
terminal only the log is printed.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import sys
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

from rich.console import Console, Group
from rich.live import Live
from rich.spinner import SPINNERS
from rich.table import Table
from rich.text import Text

from .models import BLOCKED, DONE, EXHAUSTED, Outcome
from .status import (
    PLANS,
    AgentStatus,
    Chat,
    Conversation,
    Note,
    Plan,
    RunStatus,
    _write,
    default_home,
    dependents,
    depths,
    load,
    plan_slug,
)
from .tasks import Task, render_task_detail, render_tasks_index

if TYPE_CHECKING:
    from .dsl import Flow, Unit

WAITING, RUNNING, FINISHED, STOPPED, HELD = "waiting", "running", "finished", "stopped", "held"
ICONS = {
    WAITING: ("○", "dim"),
    RUNNING: ("●", "cyan"),
    FINISHED: ("✓", "green"),
    STOPPED: ("✗", "red"),
    HELD: ("⊘", "red dim"),
}
WIDTH, BAR = 100, 15
FRAMES = SPINNERS["dots"]["frames"]
NOTES, NOTE_LENGTH = 30, 300  # progress notes kept per task, and characters of each
# PROGRESS: the parser reads comments   or, about the second acceptance criterion,   PROGRESS [x] 2: test_empty passes
REPORT = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?[*`]*PROGRESS(?:[ \t]*\[([ xX])\][ \t]*(\d+))?[*`]*:[*`]*[ \t]*(.*?)[*`]*[ \t]*$",
    re.MULTILINE,
)


def clean(text: object) -> str:
    """One line without control characters: agent text must not drive the terminal."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).split())


def headline(feedback: str) -> str:
    """For a failed command, its last line of output says more than the command itself."""
    lines = [line for line in feedback.splitlines() if line.strip()]
    return clean(lines[-1] if len(lines) > 1 and re.search(r"` exited with \d+:$", lines[0]) else feedback)


def tokens(count: int) -> str:
    """152k, 1.2M: tokens at a glance."""
    if count < 1000:
        return str(count)
    if count < 1_000_000:
        return f"{count / 1000:.0f}k" if count >= 10_000 else f"{count / 1000:.1f}k"
    return f"{count / 1_000_000:.1f}M"


def money(usd: float, used: int = 0, unpriced: bool = False, *, blank: bool = False) -> str:
    """$0.42 · 152k tok. A + means more was spent at an unknown price. Blank, if asked, when nothing was."""
    if blank and not usd and not used:
        return ""
    parts = [f"${usd:.2f}{'+' if unpriced else ''}"] if usd or not unpriced else []
    return " · ".join([*parts, *([f"{tokens(used)} tok"] if used else [])])


def limits(usd: float | None, used: int | None) -> str:
    """of $20.00 · 2.0M tok"""
    parts = [*([f"${usd:.2f}"] if usd is not None else []), *([f"{tokens(used)} tok"] if used is not None else [])]
    return f" of {' · '.join(parts)}" if parts else ""


def clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _title(unit: Unit) -> str:
    """An unnamed loop is called after the work it repeats: gather, not gather+approve."""
    worker = getattr(unit, "worker", None)
    return _title(worker) if worker and unit.name == f"{worker.name}+{unit.reviewer.name}" else unit.name


def _is_each(unit: Unit) -> bool:
    return hasattr(unit, "over")


def _stages(unit: Unit) -> list[str]:
    if _is_each(unit) or not unit.children():
        return [unit.name]
    return [name for child in unit.children() for name in _stages(child)]


@dataclass
class Row:
    """A step of the flow, or one task of an each()."""

    name: str
    unit: Unit
    state: str = WAITING
    detail: str = ""
    stages: list[str] = field(default_factory=list)
    stage: str = ""
    loops: list[list] = field(default_factory=list)  # running loops, outermost first: [path, round, limit]
    peak: tuple[int, int] | None = None  # the highest round reached, with its limit
    started: float | None = None
    elapsed: float = 0.0
    cost: float = 0.0
    tokens: int = 0
    unpriced: bool = False
    live: bool = False  # did something now, rather than only replaying an earlier run
    needs: tuple[str, ...] = ()
    tasks: dict[str, Row] = field(default_factory=dict)
    siblings: dict[str, Row] = field(default_factory=dict, compare=False, repr=False)  # the tasks of its each()
    concurrency: int = 0
    outcome: str | None = None
    reason: str = ""
    began: float | None = None  # wall clock
    ended: float | None = None
    criteria: list[str] = field(default_factory=list)  # a task's acceptance criteria
    met: set[int] = field(default_factory=set)  # those its agent says are met, counted from 1
    notes: list[Note] = field(default_factory=list)
    sessions: dict[str, Conversation] = field(default_factory=dict)  # stage -> its latest conversation
    before: AgentStatus | None = None  # what an earlier attempt of the run published about it

    @property
    def unmet(self) -> list[str]:
        """The tasks it needs that have not finished yet."""
        return [name for name in self.needs if name not in self.siblings or self.siblings[name].state != FINISHED]

    @property
    def blocks(self) -> int:
        """How many unfinished tasks wait for this one, directly or not."""
        waiting = dependents({name: row.needs for name, row in self.siblings.items()}, self.name)
        return sum(self.siblings[name].state != FINISHED for name in waiting)

    @property
    def seconds(self) -> float:
        return self.elapsed + (time.monotonic() - self.started if self.started is not None else 0)

    @property
    def rounds(self) -> tuple[int, int] | None:
        """The loop that is repeating, or the innermost one while none is."""
        if self.state != RUNNING:
            return self.peak
        repeating = [loop for loop in self.loops if loop[1] > 1]
        return tuple((repeating or self.loops)[-1][1:]) if self.loops else None

    def count(self, state: str) -> int:
        return sum(task.state == state for task in self.tasks.values())

    def start(self) -> None:
        self.state, self.started, self.loops = RUNNING, time.monotonic(), []
        self.began, self.ended, self.outcome, self.reason = self.began or time.time(), None, None, ""

    def stop(self, state: str) -> None:
        self.elapsed, self.started, self.state, self.ended = self.seconds, None, state, time.time()


class Progress:
    def __init__(
        self,
        flow: Flow,
        run_id: str,
        *,
        budget_usd: float | None = None,
        budget_tokens: int | None = None,
        on: bool = True,
        console: Console | None = None,
        directory: Path | None = None,
    ):
        self.console = console or Console(stderr=True, highlight=False)
        self.mode = (
            "off" if not on else "live" if self.console.is_terminal and not self.console.is_dumb_terminal else "log"
        )
        self.flow = flow
        self.run_id = run_id
        self.budget_usd = budget_usd
        self.budget_tokens = budget_tokens
        self.spent = 0.0
        self.tokens = 0
        self.unpriced = False
        self.roots = {name: Row(_title(unit), unit, stages=_stages(unit)) for name, unit in flow.units.items()}
        for name, row in self.roots.items():
            row.detail = self._condition(name)
        self._directory = directory  # where to publish the status for other terminals
        before = load(directory) if directory else None
        self._before = {agent.name: agent for agent in before.agents} if before else {}
        self._began = before.started if before else time.time()
        self._plans: dict[str, tuple[type[Task], list[dict], dict[str, Row]]] = {}  # each() path -> its tasks
        self._rendered: dict[Path, str] = {}
        self._rows: dict[str, Row] = {}
        self._asking: dict[str, str] = {}  # step path -> command that answers it
        self._started = time.monotonic()
        self._result: Outcome | None = None
        self._live: Live | None = None
        self._ticker: asyncio.Task | None = None

    # Lifecycle

    async def __aenter__(self) -> Self:
        if self.mode == "live":
            self._live = Live(
                console=self.console,
                auto_refresh=False,  # Redrawn from the event loop, so state never changes while drawing.
                redirect_stdout=self.console.file.isatty() and sys.stdout.isatty(),
                redirect_stderr=True,
            )
            self._live.start()
            self._ticker = asyncio.create_task(self._tick())
        return self

    async def __aexit__(self, *_) -> None:
        self._save(active=False)
        if self._live is None:
            return
        self._ticker.cancel()
        with suppress(asyncio.CancelledError):
            await self._ticker
        self._live.update(self.render(final=True), refresh=True)
        self._live.stop()

    async def _tick(self) -> None:
        while True:
            self._live.update(self.render(), refresh=True)
            await asyncio.sleep(0.1)

    def _save(self, *, active: bool = True) -> None:
        if self._directory is None:
            return
        RunStatus(
            run_id=self.run_id,
            flow=self.flow.name,
            pid=os.getpid(),
            active=active,
            started=self._began,
            updated=time.time(),
            spent=self.spent,
            tokens=self.tokens,
            unpriced=self.unpriced,
            budget=self.budget_usd,
            budget_tokens=self.budget_tokens,
            result=self._result.status if self._result else None,
            agents=[self._status(row) for row in self.roots.values()],
        ).save(self._directory)
        self._save_task_files()

    def _save_task_files(self) -> None:
        """For people: the task list and a file per task, with their progress. Agents report theirs, and
        only this process writes it, so parallel tasks and their branches never conflict over it."""
        for path, (model, items, rows) in self._plans.items():
            status: dict[str, dict[str, Any]] = {}
            for task_id, row in rows.items():
                asking = self._is_asking(row)
                state = "waiting for you" if asking else {FINISHED: "done", HELD: "blocked"}.get(row.state, row.state)
                mark = "◆" if asking else ICONS.get(row.state, ("?", ""))[0]
                rounds = f"{r[0]}/{r[1]}" if (r := row.rounds) else ""
                elapsed = clock(row.seconds) if row.seconds else ""
                cost = money(row.cost, row.tokens, row.unpriced, blank=True)
                detail = (
                    row.reason
                    or row.detail
                    or (f"needs {', '.join(row.unmet)}" if row.state == WAITING and row.unmet else "")
                )
                met = f"{len(row.met)}/{len(row.criteria)} met" if row.met else ""
                parts = (row.stage, f"round {rounds}" if rounds else "", met, elapsed, cost)
                summary = " · ".join(part for part in parts if part)
                status[task_id] = {
                    "mark": mark,
                    "state": state,
                    "stage": row.stage,
                    "round": rounds,
                    "time": elapsed,
                    "cost": cost,
                    "detail": detail,
                    "summary": summary,
                    "met": row.met,
                    "notes": row.notes,
                    "sessions": list(row.sessions.values()),
                }
            folder = self._directory / PLANS / plan_slug(path)
            folder.mkdir(parents=True, exist_ok=True)
            files = {folder / "tasks.md": render_tasks_index(items, status)}
            for item in items:
                files[folder / f"task-{item['id']}.md"] = render_task_detail(item, model, status.get(item["id"]))
            for target, text in files.items():
                if self._rendered.get(target) != text:
                    _write(target, text)
                    self._rendered[target] = text

    def _status(self, row: Row) -> AgentStatus:
        waiting = f"needs {', '.join(row.unmet)}" if row.state == WAITING and row.unmet else ""
        request = next((command for path, command in self._asking.items() if self._find(path) is row), "")
        return AgentStatus(
            name=row.name,
            state=row.state,
            stage=row.stage,
            detail=row.detail or waiting,
            round=row.rounds,
            seconds=row.seconds,
            since=time.time() if row.started is not None else None,
            cost=row.cost,
            tokens=row.tokens,
            unpriced=row.unpriced,
            asking=self._is_asking(row),
            request=request,
            needs=list(row.needs),
            stages=row.stages,
            outcome=row.outcome,
            reason=row.reason,
            began=row.began,
            ended=row.ended,
            concurrency=row.concurrency,
            met=sorted(row.met),
            notes=row.notes,
            sessions=list(row.sessions.values()),
            tasks=[self._status(task) for task in row.tasks.values()],
        )

    def where(self, path: str) -> tuple[str, str]:
        """The agent and stage names that people use for a step's path."""
        row, last = self._find(path), path.rsplit("/", 1)[-1]
        stage = re.sub(r"[#~]\d+$", "", last)
        return (row.name, row.name if path in self._rows else stage) if row else (stage, stage)

    # What the engine reports

    def _find(self, path: str) -> Row | None:
        """The row that contains this step."""
        while path:
            if path in self._rows:
                return self._rows[path]
            path = path[: path.rfind("[" if path.endswith("]") else "/")] if re.search(r"[/\]]", path) else ""
        return None

    def begin(self, path: str, unit: Unit) -> None:
        row = self._find(path)
        if row is None:
            row = self._rows[path] = self.roots[unit.name]
            row.start()
            self._log_start(row)
        if _is_each(unit) or not unit.children():
            row.stage = unit.name
        self._save()

    def end(self, path: str, outcome: Outcome) -> None:
        row = self._rows.get(path)
        if row is not None:
            self._finish(row, outcome)
        elif (row := self._find(path)) and row.loops and row.loops[-1][0] == path:
            row.loops.pop()
        self._save()

    def live(self, path: str) -> None:
        if row := self._find(path):
            row.live = True

    def round(self, path: str, number: int, limit: int) -> None:
        row = self._find(path)
        if number == 1:
            row.loops.append([path, number, limit])
        else:
            row.loops[-1][1] = number
        if row.peak is None or number > row.peak[0]:
            row.peak = (number, limit)
        self._save()

    def changes_requested(self, path: str, reviewer: Unit, feedback: str) -> None:
        row = self._find(path)
        if row.live:
            self.log("↻", row.name, f"{_title(reviewer)} asked for changes: {headline(feedback)}", style="yellow")

    def retrying(self, path: str, reason: str, delay: float) -> None:
        self.log("↻", self.where(path)[0], f"{clean(reason)}; trying again in {delay}s", style="yellow")

    def schedule(self, path: str, tasks: list[Task], body: Unit, concurrency: int) -> None:
        parent = self._find(path)
        parent.concurrency = concurrency
        parent.tasks = {}
        earlier = self._before.get(parent.name)
        before = {task.name: task for task in earlier.tasks} if earlier else {}
        for task in tasks:
            row = Row(
                task.id,
                body,
                stages=_stages(body),
                needs=tuple(task.depends_on),
                siblings=parent.tasks,
                criteria=task.acceptance,
                before=before.get(task.id),
            )
            if row.before:
                self._remember(row, row.before)
            parent.tasks[task.id] = self._rows[f"{path}[{task.id}]"] = row
        plan = [{k: v for k, v in task.model_dump(mode="json").items() if k != "title" or v} for task in tasks]
        self._plans[path] = (type(tasks[0]) if tasks else Task, plan, parent.tasks)
        if self._directory is not None:
            wanted = {f"task-{task.id}.md" for task in tasks}
            for file in (self._directory / PLANS / plan_slug(path)).glob("task-*.md"):
                if file.name not in wanted:
                    file.unlink()  # of a plan that has been replaced
            Plan(path=path, concurrency=concurrency, stages=_stages(body), tasks=plan).save(self._directory)
        self._save()

    def criteria(self, path: str) -> list[str]:
        """The acceptance criteria of the task this step works on; none outside each()."""
        row = self._find(path)
        return row.criteria if row else []

    def reported(self, path: str, text: str) -> None:
        """Pick the progress out of what a task's agent said."""
        row = self._find(path)
        if row is None or not row.criteria:
            return
        found = False
        for mark, number, said in REPORT.findall(text):
            if number and not 1 <= int(number) <= len(row.criteria):
                continue
            if number:
                (row.met.discard if mark == " " else row.met.add)(int(number))
                said = f"{'met' if mark != ' ' else 'not met'}: {row.criteria[int(number) - 1]}" + (
                    said and f" ({said})"
                )
            if said := clean(said)[:NOTE_LENGTH]:
                found = True
                row.notes = [*row.notes, Note(time=time.time(), stage=self.where(path)[1], text=said)][-NOTES:]
        if found:
            self._save()

    def session(self, path: str, id: str, chat: Chat | None) -> None:
        """Which conversation a step is having."""
        row, stage = self._find(path), self.where(path)[1]
        if row is None:
            return
        command = ""
        if chat and self._directory is not None:
            chat.save(self._directory, row.name, stage)
            home = self._directory.parent.parent
            options = [] if home == default_home().resolve() else ["--home", str(home)]
            command = shlex.join(["fac", *options, "chat", "--id", self.run_id, f"{row.name}/{stage}"])
        conversation = Conversation(stage=stage, id=id, open=command)
        if row.sessions.get(stage) != conversation:
            row.sessions.pop(stage, None)  # so that the latest is last
            row.sessions[stage] = conversation
            self._save()

    def task_started(self, path: str) -> None:
        self._rows[path].start()
        self._log_start(self._rows[path])

    def task_held(self, path: str, unmet: list[str]) -> None:
        row = self._rows[path]
        row.state, row.detail = HELD, f"blocked by {', '.join(unmet)}"
        row.outcome, row.reason, row.ended = BLOCKED, row.detail, time.time()
        self._save()
        self.log("⊘", row.name, row.detail, style="red")

    def cost(self, path: str, usd: float, used: int = 0, *, priced: bool = True) -> None:
        self.spent += usd
        self.tokens += used
        self.unpriced = self.unpriced or not priced
        if row := self._find(path):
            row.cost += usd
            row.tokens += used
            row.unpriced = row.unpriced or not priced
        self._save()

    def asking(self, path: str, command: str) -> None:
        self._asking[path] = command
        self._save()
        if self.mode != "live":
            self._print(Text(f"Waiting for you: {command}", "yellow"))

    def answered(self, path: str) -> None:
        self._asking.pop(path, None)
        self._save()

    def finished(self, outcome: Outcome) -> None:
        self._result = outcome
        if self.mode == "log":
            self._print(self._summary())

    # The permanent log

    def _print(self, text: Text) -> None:
        self.console.print(text, soft_wrap=self.mode != "live")

    def message(self, text: str) -> None:
        self._print(Text(clean(text), "yellow"))

    def log(self, icon: str, name: str, text: str, *, style: str = "", extra: str = "") -> None:
        if self.mode == "off":
            return
        width = max(len(row.name) for row in (*self.roots.values(), *self._rows.values()))
        line = Text.assemble(
            (time.strftime("%H:%M:%S  "), "dim"), (f"{icon} ", style), f"{name:<{width}}  ", (text, style)
        )
        if extra:
            line.append(f"  {extra}", "dim")
        if self.mode == "live":
            line.truncate(self.console.width, overflow="ellipsis")
        self._print(line)

    def _log_start(self, row: Row) -> None:
        if self.mode == "log":  # The live view already shows what is running.
            self.log("▶", row.name, "started")

    def _finish(self, row: Row, outcome: Outcome) -> None:
        row.stop(FINISHED if outcome.status == DONE else STOPPED)
        before = self._before.get(row.name) if row in self.roots.values() else row.before
        if not row.live and before:
            self._restore(row, before)
        row.outcome = outcome.status
        if outcome.status == DONE:
            files = []
            for name, artifact in outcome.artifacts.items():
                if artifact.path and row in self.roots.values() and name in _outputs(row.unit):
                    files.append(Path(artifact.path).name)
                    if artifact.kind == "json" and isinstance(value := artifact.load(), list):
                        files.append(f"{len(value)} {name}")
            row.detail = ", ".join(files) or row.unit.verb
            said = row.unit.verb + (f" in round {row.peak[0]}" if row.peak else "")
        else:
            exhausted = outcome.status == EXHAUSTED and "Last feedback:\n" in outcome.feedback
            reason = headline(outcome.feedback.split("Last feedback:\n")[-1] if exhausted else outcome.feedback)
            row.detail = clean(f"{row.stage}: {reason}" if reason and len(row.stages) > 1 else reason or outcome.status)
            row.reason = reason
            said = clean(f"{outcome.status}: {reason}" if reason else outcome.status)
        if row.live:
            spent = money(row.cost, row.tokens, row.unpriced, blank=True)
            extra = clock(row.seconds) + (f"  {spent}" if spent else "")
            ok = outcome.status == DONE
            self.log("✓" if ok else "✗", row.name, said, style="green" if ok else "red", extra=extra)

    @staticmethod
    def _remember(row: Row, before: AgentStatus) -> None:
        row.met, row.notes = set(before.met), before.notes
        row.sessions = {conversation.stage: conversation for conversation in before.sessions}

    def _restore(self, row: Row, before: AgentStatus) -> None:
        """Keep the figures of work that an earlier attempt did."""
        row.elapsed, row.cost, row.peak, row.stage = before.seconds, before.cost, before.round, before.stage
        row.tokens, row.unpriced = before.tokens, before.unpriced
        row.began, row.ended = before.began or row.began, before.ended or row.ended
        row.concurrency = before.concurrency or row.concurrency
        self._remember(row, before)
        body = next((unit.body for unit in row.unit.walk() if _is_each(unit)), None)
        row.tasks = {}
        if body is None:
            return
        for task in before.tasks:
            restored = Row(
                task.name,
                body,
                state=task.state,
                detail=task.detail,
                stages=task.stages or _stages(body),
                needs=tuple(task.needs),
                siblings=row.tasks,
                outcome=task.outcome,
                reason=task.reason,
                began=task.began,
                ended=task.ended,
            )
            self._restore(restored, task)
            row.tasks[task.name] = restored

    # The live view

    def _condition(self, name: str) -> str:
        """Why a step may never run, when it is only reached from an unusual outcome."""
        arriving = [(source, outcome) for (source, outcome), target in self.flow.edges.items() if target == name]
        if not arriving or name == self.flow.entry.name or any(outcome == DONE for _, outcome in arriving):
            return ""
        return "only if " + " or ".join(f"{_title(self.flow.units[s])} is {o}" for s, o in arriving)

    def _is_asking(self, row: Row) -> bool:
        return any(self._find(path) is row for path in self._asking)

    def _detail(self, row: Row) -> Text:
        if self._is_asking(row):
            blocks = row.blocks
            return Text("waiting for you" + (f" · blocks {blocks}" if blocks else ""), "yellow")
        if row.tasks:
            return self._fan(row)
        if row.state == RUNNING and len(row.stages) > 1:
            text, current = Text(), row.stages.index(row.stage) if row.stage in row.stages else 0
            for index, stage in enumerate(row.stages):
                style = "green" if index < current else "bold cyan" if index == current else "dim"
                text.append(" › " if index else "", "dim").append(stage, style)
            return text
        if row.state == WAITING:
            if row.unit in self.flow.units.values() and _is_each(row.unit):
                return Text(f"runs up to {row.unit.concurrency} at a time", "dim")
            if row.detail or not row.needs:
                return Text(row.detail, "dim")
            return Text(f"needs {', '.join(row.unmet)}" if row.unmet else "ready", "dim")
        return Text(row.detail if row.state != RUNNING else "", {STOPPED: "red", HELD: "red dim"}.get(row.state, "dim"))

    def _fan(self, row: Row) -> Text:
        total, parts = len(row.tasks), []
        bar = Text()
        used = 0
        reached = 0
        for state, style in ((FINISHED, "green"), (RUNNING, "cyan"), (STOPPED, "red"), (HELD, "red")):
            reached += row.count(state)
            end = round(BAR * reached / total)
            bar.append("━" * (end - used), style)
            used = end
        bar.append("━" * (BAR - used), "bright_black")
        parts.append((f"  {row.count(FINISHED)}/{total} done", ""))
        if row.state == RUNNING:
            parts.append((f" · {row.count(RUNNING)}/{row.concurrency} running", "cyan"))
        if waiting := row.count(WAITING):
            parts.append((f" · {waiting} waiting", "dim"))
        if stopped := row.count(STOPPED) + row.count(HELD):
            parts.append((f" · {stopped} stopped", "red"))
        return Text.assemble(bar, *parts)

    def _lines(self, rows: Mapping[str, Row], depth: int = 0) -> list[tuple[int, Row]]:
        """Tasks come after the ones they need."""
        level = depths({name: row.needs for name, row in rows.items()})
        lines = []
        for row in sorted(rows.values(), key=lambda row: level.get(row.name, 0)):
            lines += [(depth, row), *self._lines(row.tasks, depth + 1)]
        return lines

    def _fit(self, lines: list[tuple[int, Row]], height: int) -> tuple[list[tuple[int, Row]], Text | None]:
        """Keep steps, then tasks that need attention or are running, when not everything fits."""
        if len(lines) <= height:
            return lines, None

        def priority(index: int) -> tuple[int, int]:
            depth, row = lines[index]
            if depth == 0:
                return 0, index
            return (
                1 if self._is_asking(row) else {STOPPED: 2, RUNNING: 3, WAITING: 4, HELD: 5}.get(row.state, 6)
            ), index

        kept = set(sorted(range(len(lines)), key=priority)[: max(height - 1, 1)])
        hidden = [row.state for index, (_, row) in enumerate(lines) if index not in kept]
        names = (
            (RUNNING, "running"),
            (STOPPED, "stopped"),
            (FINISHED, "done"),
            (WAITING, "waiting"),
            (HELD, "blocked"),
        )
        counts = [f"{hidden.count(state)} {name}" for state, name in names if state in hidden]
        return [line for index, line in enumerate(lines) if index in kept], Text(f"   … {', '.join(counts)}", "dim")

    def _summary(self) -> Text:
        outcome = self._result
        if outcome is None:
            text = Text.assemble(("✗ interrupted", "red"))
        elif outcome.status == DONE:
            spent = money(self.spent, self.tokens, self.unpriced)
            return Text.assemble(("✓ done", "bold green"), f"  {clock(self._total())}  {spent}")
        else:
            text = Text.assemble((f"✗ {outcome.status}", "bold red"), f"  {clean(outcome.feedback)}")
            text.truncate(WIDTH * 2, overflow="ellipsis")
        advice = "raise the limit and run" if outcome and outcome.status == EXHAUSTED else "run"
        return text.append(f'\n  To continue, {advice} again with id "{self.run_id}"', "dim")

    def _total(self) -> float:
        return time.monotonic() - self._started

    def render(self, *, final: bool = False) -> Group:
        width = min(self.console.width, WIDTH)
        head = Table.grid(expand=True)
        head.add_column(no_wrap=True, overflow="ellipsis")
        head.add_column(justify="right", no_wrap=True)
        head.add_row(
            Text.assemble((self.flow.name, "bold"), (f"  run {self.run_id}", "dim")),
            Text.assemble(
                clock(self._total()),
                (f"   {money(self.spent, self.tokens, self.unpriced)}", "bold"),
                (limits(self.budget_usd, self.budget_tokens), "dim"),
            ),
        )
        below: list[Text] = []
        if final:
            below = [Text(""), self._summary()]
        elif self._asking:
            command, more = next(iter(self._asking.values())), len(self._asking) - 1
            text = Text.assemble(("◆ Your turn  ", "bold yellow"), "If no window is open, run:\n  ", (command, "bold"))
            if more:
                text.append(f"\n  {more} more waiting, see: fac inbox", "dim")
            below = [Text(""), text]
        lines, hidden = self._lines(self.roots), None
        if not final:
            taken = 4 + sum(len(text.wrap(self.console, width, no_wrap=False)) for text in below)
            lines, hidden = self._fit(lines, max(self.console.height - taken, 3))
        table = Table.grid(expand=True, padding=(0, 2, 0, 0))
        table.add_column(no_wrap=True, overflow="ellipsis", max_width=max(width // 3, 12))
        table.add_column(no_wrap=True, overflow="ellipsis", ratio=1)
        table.add_column(no_wrap=True, min_width=9)
        table.add_column(no_wrap=True, min_width=5, justify="right")
        spinner = FRAMES[int(time.monotonic() * 1000 / SPINNERS["dots"]["interval"]) % len(FRAMES)]
        for depth, row in lines:
            icon, style = ICONS[row.state]
            if row.state == RUNNING and not final:
                icon, style = ("◆", "bold yellow") if self._is_asking(row) else (icon if row.tasks else spinner, style)
            label = {RUNNING: "bold", WAITING: "dim", HELD: "dim"}.get(row.state, "")
            rounds = Text()
            if row.rounds:
                number, maximum = row.rounds
                near = number >= maximum - 1 and number > 1
                rounds = Text(f"round {number}/{maximum}", "yellow" if near and row.state != FINISHED else "dim")
            table.add_row(
                Text.assemble("   " * depth, (icon, style), " ", (row.name, label)),
                self._detail(row),
                rounds,
                Text(clock(row.seconds) if row.seconds or row.state == RUNNING else "", "dim"),
            )
        parts = [Text(""), head, Text("─" * width, "dim"), table, *([hidden] if hidden else []), *below]
        frame = Table.grid()
        frame.add_column(width=width)
        frame.add_row(Group(*parts))
        return Group(frame)


def _outputs(unit: Unit) -> set[str]:
    return {name for part in unit.walk() for name in getattr(part, "outputs", {})}
