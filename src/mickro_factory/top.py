"""`fac top`: one screen with every task of a run and what each is doing, live or afterwards.

Only reads the files the run publishes (status.json, activity.jsonl, plans/), so it cannot
affect the run; `fac watch` and `fac review` take over the terminal when asked.
"""

from __future__ import annotations

import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from rich.console import Group
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Footer, RichLog, Static

from .activity import ActivityReader, Entry
from .progress import FINISHED, HELD, ICONS, RUNNING, STOPPED, WAITING, clean, clock, limits, money
from .status import PLANS, AgentStatus, RunStatus, dependents, depths, load, plans
from .watch import MARKS, visible, word

POLL_SECONDS = 0.5
FILTERS = ("all", "active", "attention", "done")
ASKING = ("◆", "bold yellow")
COLUMNS = ("", "task", "stages", "round", "time", "cost", "now")
HISTORY = 500  # activity lines kept in the panel


@dataclass(frozen=True)
class Attempt:
    """One run of a stage, from its start and end entries in activity.jsonl."""

    agent: str
    stage: str
    round: int
    start: float
    end: float | None  # None while it runs
    result: str


def attempts(entries: Iterable[Entry]) -> dict[str, list[Attempt]]:
    """Every stage each agent ran, in order, with how it ended."""
    started: dict[str, Entry] = {}
    found: dict[str, list[Attempt]] = {}
    for entry in entries:
        if entry.kind == "start":
            started[entry.path] = entry
        elif entry.kind == "end" and (begin := started.pop(entry.path, None)):
            found.setdefault(entry.agent, []).append(_attempt(begin, entry.time, entry.text))
    for begin in started.values():
        found.setdefault(begin.agent, []).append(_attempt(begin, None, RUNNING))
    for items in found.values():
        items.sort(key=lambda attempt: attempt.start)
    return found


def _attempt(begin: Entry, end: float | None, text: str) -> Attempt:
    number = re.search(r"#(\d+)$", begin.path)
    result = clean(text.splitlines()[0]) if text.strip() else "?"
    return Attempt(begin.agent, begin.stage, int(number[1]) if number else 1, begin.time, end, result)


@dataclass(frozen=True)
class Line:
    """A row of the list: a step, or one task of an each()."""

    key: str
    depth: int
    agent: AgentStatus
    unmet: tuple[str, ...]  # what it needs that has not finished
    blocks: int  # unfinished tasks that wait for it


def attention(agent: AgentStatus) -> bool:
    return agent.asking or agent.state in {STOPPED, HELD}


def _kept(agent: AgentStatus, wanted: str) -> bool:
    return (
        wanted == "all"
        or (wanted == "active" and (agent.state == RUNNING or attention(agent)))
        or (wanted == "attention" and attention(agent))
        or (wanted == "done" and agent.state == FINISHED)
    )


def lines(agents: Sequence[AgentStatus], wanted: str = "all", depth: int = 0, parent: str = "") -> list[Line]:
    """Steps in flow order, tasks after the tasks they need; steps stay whatever the filter."""
    needs = {agent.name: agent.needs for agent in agents}
    level, done = depths(needs), {agent.name for agent in agents if agent.state == FINISHED}
    found = []
    for agent in sorted(agents, key=lambda agent: level.get(agent.name, 0)):
        key = f"{parent}/{agent.name}" if parent else agent.name
        if depth == 0 or agent.tasks or _kept(agent, wanted):
            unmet = tuple(name for name in agent.needs if name not in done)
            blocks = len(dependents(needs, agent.name) - done)
            found.append(Line(key, depth, agent, unmet, blocks))
        found += lines(agent.tasks, wanted, depth + 1, key)
    return found


def icon(agent: AgentStatus) -> tuple[str, str]:
    return ASKING if agent.asking else ICONS.get(agent.state, ("?", ""))


def pipeline(agent: AgentStatus) -> Text:
    """The first letter of each stage: done ones green, the current one highlighted."""
    text, stages = Text(), agent.stages
    if agent.state == WAITING or len(stages) < 2:
        return text
    current = stages.index(agent.stage) if agent.stage in stages else len(stages)
    for index, stage in enumerate(stages):
        if agent.state == FINISHED or index < current:
            style = "green"
        elif index == current:
            style = "bold yellow" if agent.asking else {STOPPED: "bold red", HELD: "red"}.get(agent.state, "bold cyan")
        else:
            style = "bright_black"
        text.append(" " if index else "").append(stage[:1], style)
    return text


class Top(App):
    """Read-only: polls the run's files and never writes to its directory."""

    TITLE = "fac top"
    CSS = """
    #head { height: 1; padding: 0 1; }
    #main { height: 1fr; }
    #rows { width: 3fr; }
    #side { width: 2fr; border-left: solid $panel-lighten-2; }
    #about { height: auto; max-height: 50%; padding: 0 1; }
    #log { height: 1fr; padding: 0 1; }
    """
    BINDINGS: ClassVar = [
        Binding("j", "move(1)", "down", show=False),
        Binding("k", "move(-1)", "up", show=False),
        Binding("n", "next", "next to look at"),
        Binding("f", "filter", "filter"),
        Binding("w", "watch", "watch"),
        Binding("r", "review", "review"),
        Binding("q", "quit", "quit"),
    ]

    def __init__(self, directory: Path, home: Path):
        super().__init__()
        self.directory, self.home = directory, home
        self.status: RunStatus | None = None
        self.plans: dict[str, dict] = {}
        self.entries: list[Entry] = []
        self.wanted = FILTERS[0]
        self.selected: str | None = None
        self._reader = ActivityReader(directory / "activity.jsonl")
        self._seen: tuple[float, float] = (0.0, 0.0)  # modification times of status.json and plans/
        self._shown: str | None = None  # whose activity the panel shows

    def compose(self) -> ComposeResult:
        yield Static(id="head")
        with Horizontal(id="main"):
            yield DataTable(id="rows", cursor_type="row")
            with Vertical(id="side"):
                with VerticalScroll(id="about"):
                    yield Static(id="details")
                yield RichLog(id="log", wrap=True, markup=False, max_lines=HISTORY)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for name in COLUMNS:
            table.add_column(name, key=name or "icon")
        self.poll()
        self.set_interval(POLL_SECONDS, self.poll)

    # Reading

    def poll(self) -> None:
        changed = self._read()
        new = list(self._reader.new())
        self.entries += new
        if self.status and (changed or new or self.status.running):
            self.redraw(new)

    def _read(self) -> bool:
        times = tuple(_mtime(path) for path in (self.directory / "status.json", self.directory / PLANS))
        if times == self._seen:
            return False
        if status := load(self.directory):  # Replaced atomically, so never half written.
            self.status, self._seen = status, times
        self.plans = {task["id"]: task for plan in plans(self.directory) for task in plan.tasks if "id" in task}
        return True

    @property
    def now(self) -> float:
        """A run that has stopped is shown as it was at its last update."""
        return time.time() if self.status.running else self.status.updated

    def lines(self) -> list[Line]:
        return lines(self.status.agents, self.wanted)

    def current(self) -> Line | None:
        return next((line for line in self.lines() if line.key == self.selected), None)

    # Drawing

    def redraw(self, new: Sequence[Entry] = ()) -> None:
        self.query_one("#head", Static).update(self.header())
        table, shown = self.query_one(DataTable), self.lines()
        keys = [line.key for line in shown]
        if [str(key.value) for key in table.rows] != keys:
            selected = self.selected
            table.clear()
            for line in shown:
                table.add_row(*self.cells(line), key=line.key)
            if selected in keys:
                table.move_cursor(row=keys.index(selected), animate=False)
        else:
            for line in shown:
                for column, value in zip(COLUMNS, self.cells(line), strict=True):
                    table.update_cell(line.key, column or "icon", value)
        if self.selected not in keys:
            self.selected = keys[table.cursor_row] if keys and table.cursor_row < len(keys) else None
        self.show(new)

    def header(self) -> Text:
        status = self.status
        tasks = [agent for _, agent in status.walk() if not agent.tasks]
        counts = {state: sum(agent.state == state for agent in tasks) for state in ICONS}
        budget = limits(status.budget, status.budget_tokens)
        state = status.state
        text = Text.assemble(
            (clean(status.flow), "bold"),
            (f"  run {status.run_id}  ", "dim"),
            clock(self.now - status.started),
            (f"   {money(status.spent, status.tokens, status.unpriced)}", "bold"),
            (budget, "dim"),
            "   ",
            (state, {"done": "green", "running": "cyan", "waiting for you": "yellow"}.get(state, "red")),
            "   ",
        )
        for state, (mark, style) in ICONS.items():
            text.append(f"{mark}{counts[state]} ", style)
        text.append(f"◆{sum(agent.asking for agent in tasks)}", "yellow")
        return text.append(f"   filter: {self.wanted}", "dim")

    def cells(self, line: Line) -> list[Text]:
        agent = line.agent
        mark, style = icon(agent)
        weight = {RUNNING: "bold", WAITING: "dim", HELD: "dim"}.get(agent.state, "")
        rounds = f"{agent.round[0]}/{agent.round[1]}" if agent.round and agent.state != WAITING else ""
        seconds = self.seconds(agent)
        return [
            Text(mark, style),
            Text("  " * line.depth + agent.name, weight),
            pipeline(agent),
            Text(rounds, "yellow" if agent.round and agent.round[0] > 1 and agent.state == RUNNING else "dim"),
            Text(clock(seconds) if seconds else "", "dim"),
            Text(money(agent.cost, agent.tokens, agent.unpriced, blank=True), "dim"),
            self.hint(line),
        ]

    def seconds(self, agent: AgentStatus) -> float:
        return agent.seconds + (self.now - agent.since if agent.since and agent.state == RUNNING else 0)

    def hint(self, line: Line) -> Text:
        agent = line.agent
        if agent.asking:
            return Text("waiting for you" + (f" · blocks {line.blocks}" if line.blocks else "") + "  [r]", "yellow")
        if agent.state == RUNNING and not self.status.running:
            return Text("interrupted", "red")
        if agent.state == WAITING and agent.needs:
            return Text(f"needs {', '.join(line.unmet)}" if line.unmet else "ready", "dim")
        if agent.state in {STOPPED, HELD}:
            return Text(clean(agent.reason or agent.detail or agent.outcome or ""), "red")
        if agent.state == RUNNING and not agent.tasks:
            last = next((entry for entry in reversed(self.entries) if entry.agent == agent.name), None)
            said = last.text.strip().splitlines()[0] if last and last.kind != "start" and last.text.strip() else ""
            return Text(clean(said or agent.stage), "dim")
        return Text(clean(agent.detail), "dim")

    def show(self, new: Sequence[Entry] = ()) -> None:
        """The selected row's details, and its activity in the panel below them."""
        line, log = self.current(), self.query_one(RichLog)
        if line is None:
            self.query_one("#details", Static).update("")
            log.clear()
            self._shown = None
            return
        self.query_one("#details", Static).update(self.details(line))
        name = line.agent.name
        if self._shown != name:
            self._shown, new = name, self.entries
            log.clear()
        for entry in [entry for entry in new if entry.agent == name][-HISTORY:]:
            text = visible(entry.text).strip().splitlines()
            mark = {"start": "┌", "end": "└"}.get(entry.kind, MARKS.get(entry.kind, " "))
            said = clean(text[0]) if text else ""
            log.write(Text.assemble((f"{mark} ", "cyan"), (f"{clean(entry.stage):<8} ", "dim"), said))

    def details(self, line: Line) -> Group:
        agent, parts = line.agent, []
        mark, style = icon(agent)
        state = "waiting for you" if agent.asking else word(agent.state)
        parts.append(Text.assemble((f"{mark} {agent.name}", "bold"), "  ", (state, style)))
        if plan := self.plans.get(agent.name) if line.depth else None:
            parts.append(Text(visible(str(plan.get("goal", ""))).strip()))
            parts += [Text(f"  ☐ {clean(item)}", "dim") for item in plan.get("acceptance", [])]
        if agent.needs:
            parts.append(Text("needs: " + ", ".join(agent.needs), "dim"))
        siblings = next((parent.tasks for _, parent in self.status.walk() if agent in parent.tasks), [])
        if users := [task.name for task in siblings if agent.name in task.needs]:
            parts.append(Text("needed by: " + ", ".join(users), "dim"))
        for attempt in attempts(self.entries).get(agent.name, []):
            end = attempt.end if attempt.end is not None else self.now
            result = attempt.result if attempt.end is not None or self.status.running else "interrupted"
            colour = "green" if result == "done" else "cyan" if result == RUNNING else "red"
            parts.append(
                Text.assemble(
                    f"  {clean(attempt.stage):<10}",
                    (f"#{attempt.round:<3}", "dim"),
                    (f"{result:<12}", colour),
                    (clock(max(end - attempt.start, 0)), "dim"),
                )
            )
        if agent.state in {STOPPED, HELD} and (agent.reason or agent.outcome):
            parts.append(Text(clean(f"{agent.outcome or word(agent.state)}: {agent.reason}"), "red"))
        if agent.asking:
            parts.append(Text(f"◆ {clean(agent.request) or 'fac review'}   press r", "bold yellow"))
        return Group(*parts)

    # Keys

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key.value is not None:
            self.selected = str(event.row_key.value)
            self.show()

    def action_move(self, step: int) -> None:
        table = self.query_one(DataTable)
        table.move_cursor(row=max(table.cursor_row + step, 0))

    def action_filter(self) -> None:
        self.wanted = FILTERS[(FILTERS.index(self.wanted) + 1) % len(FILTERS)]
        self.redraw()

    def action_next(self) -> None:
        """The next task that is asking for you, or has stopped."""
        shown = self.lines()
        keys = [line.key for line in shown]
        start = keys.index(self.selected) + 1 if self.selected in keys else 0
        for line in shown[start:] + shown[:start]:
            if not line.agent.tasks and attention(line.agent):
                self.query_one(DataTable).move_cursor(row=keys.index(line.key))
                return
        self.notify("Nothing needs you.")

    def command(self, action: str, agent: str) -> list[str]:
        base = [sys.executable, "-m", "mickro_factory", "--home", str(self.home), action]
        return [*base, "--id", self.status.run_id, agent]

    def action_watch(self) -> None:
        if line := self.current():
            self.hand_over(self.command("watch", line.agent.name))

    def action_review(self) -> None:
        line = self.current()
        if line is None or not line.agent.asking:
            self.notify("Nothing is waiting for you here. Press n for the next one.")
            return
        self.hand_over(self.command("review", line.agent.name))

    def hand_over(self, command: list[str]) -> None:
        """Let another command use the terminal, then come back."""
        with self.suspend():
            # asyncio.run()'s SIGINT handler cancels the app task on Ctrl-C, which would exit fac top
            # after returning. A Python no-op handler ignores SIGINT in the parent while exec resets
            # it to SIG_DFL in the child (unlike SIG_IGN).
            previous = signal.signal(signal.SIGINT, lambda *_: None)
            try:
                result = subprocess.run(command, check=False)
                if result.returncode not in (130, -signal.SIGINT):
                    signal.signal(signal.SIGINT, signal.default_int_handler)
                    input("\nPress Enter to return to fac top. ")
            except (KeyboardInterrupt, EOFError):
                pass
            finally:
                signal.signal(signal.SIGINT, previous)
        self.poll()


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
