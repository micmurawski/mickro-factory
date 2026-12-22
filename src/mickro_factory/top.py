"""`fac top`: one screen with every task of a run and what each is doing, live or afterwards.

Only reads the files the run publishes (status.json, activity.jsonl, plans/), so it cannot
affect the run; `fac watch` and `fac review` take over the terminal when asked.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from .activity import ActivityReader, Entry
from .progress import FINISHED, HELD, ICONS, RUNNING, STOPPED, WAITING, clean, clock, limits, money
from .status import LAUNCH, PLANS, AgentStatus, RunStatus, dependents, depths, load, plans
from .terminal import DefaultTerminal, NoTerminal, TerminalError
from .watch import MARKS, STYLES, visible, word

POLL_SECONDS = 0.5
NOTES = 6  # reported progress shown in the details
FILTERS = ("all", "active", "attention", "done")
ASKING = ("◆", "bold yellow")
COLUMNS = ("", "task", "stages", "round", "time", "cost", "now")
HISTORY = 300  # activity entries shown; copying takes all of them
CLIPBOARDS = (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"])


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


def brief(entry: Entry) -> Text:
    """An entry on one line."""
    text = visible(entry.text).strip().splitlines()
    mark = {"start": "┌", "end": "└"}.get(entry.kind, MARKS.get(entry.kind, " "))
    return Text.assemble((f"{mark} ", "cyan"), (f"{clean(entry.stage):<8} ", "dim"), clean(text[0]) if text else "")


def full(entry: Entry) -> Text:
    """All of an entry, as it is read in a session and copied from it."""
    said, at = visible(entry.text).strip(), time.strftime("%H:%M:%S", time.localtime(entry.time))
    if entry.kind == "start":
        number = re.search(r"#(\d+)$", entry.path)
        title = clean(entry.stage) + (f"  round {number[1]}" if number else "")
        return Text(f"\n── {title}  {at} ──", "bold")
    if entry.kind == "end":
        done = said.splitlines()[:1] == ["done"]
        return Text(f"{'✓' if done else '✗'} {said}", "green" if done else "red")
    return Text(f"{MARKS[entry.kind]} {said}", STYLES[entry.kind])


def to_clipboard(text: str) -> None:
    """With this machine's own tool: some terminals ignore the escape sequence that Textual sends."""
    if os.environ.get("SSH_CONNECTION"):
        return  # The tool would fill the clipboard of the wrong machine.
    for command in CLIPBOARDS:
        if shutil.which(command[0]):
            with suppress(OSError, subprocess.SubprocessError):
                quiet = subprocess.DEVNULL  # xclip stays behind to serve the text, so don't wait for its output
                subprocess.run(command, input=text.encode(), stdout=quiet, stderr=quiet, timeout=2, check=True)
                return


class Session(Screen):
    """Everything one agent did, in full. Drag to select across entries."""

    CSS = """
    #title { padding: 0 1; max-height: 40%; height: auto; border-bottom: solid $panel-lighten-2; }
    #session { height: 1fr; padding: 0 1; }
    #session Static { height: auto; }
    """
    BINDINGS: ClassVar = [Binding("escape,enter", "app.pop_screen", "back")]

    def __init__(self, key: str):
        super().__init__()
        self.key = key

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="title"):
            yield Static(id="about-session")
        yield VerticalScroll(id="session")
        yield Footer()

    def on_mount(self) -> None:
        line = self.app.find(self.key)
        self.show(self.app.activity(line.agent.name) if line else [])
        self.query_one("#session").focus()

    def show(self, new: Sequence[Entry]) -> None:
        if (line := self.app.find(self.key)) is None:
            return
        self.query_one("#about-session", Static).update(self.app.details(line))
        log = self.query_one("#session", VerticalScroll)
        entries = [entry for entry in new if entry.agent == line.agent.name][-HISTORY:]
        if not entries:
            return
        following = log.max_scroll_y - log.scroll_y <= 1  # Someone reading further up is not moved.
        log.mount(*(Static(full(entry)) for entry in entries))
        if len(old := log.query(Static)) > HISTORY and following and not self.selections:
            for widget in list(old)[:-HISTORY]:
                widget.remove()
        if following and not self.selections:
            log.scroll_end(animate=False)


class Top(App):
    """Polls the run's files. Only T and R change the run, through fac retry and fac resume."""

    TITLE = "fac top"
    CSS = """
    #head { height: 1; padding: 0 1; }
    #main { height: 1fr; }
    #rows { width: 3fr; }
    #side { width: 2fr; border-left: solid $panel-lighten-2; }
    #about { height: auto; max-height: 50%; padding: 0 1; }
    #log { height: 1fr; padding: 0 1; border-top: solid $panel-lighten-2; }
    """
    BINDINGS: ClassVar = [
        Binding("j", "move(1)", "down", show=False),
        Binding("k", "move(-1)", "up", show=False),
        Binding("o", "open", "open"),
        Binding("n", "next", "next to look at"),
        Binding("f", "filter", "filter"),
        Binding("w", "watch", "watch"),
        Binding("r", "review", "review"),
        Binding("c", "chat", "chat"),
        Binding("y", "copy", "copy"),
        Binding("T", "retry", "retry task"),
        Binding("R", "resume", "resume"),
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
        self._retrying: str | None = None  # the task T was pressed on once, to be confirmed

    def compose(self) -> ComposeResult:
        yield Static(id="head")
        with Horizontal(id="main"):
            yield DataTable(id="rows", cursor_type="row")
            with Vertical(id="side"):
                with VerticalScroll(id="about"):
                    yield Static(id="details")
                with VerticalScroll(id="log"):
                    yield Static(id="activity")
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
        if isinstance(self.screen, Session):
            self.screen.show(new)
        main = self.screen_stack[0]
        main.query_one("#head", Static).update(self.header())
        table, shown = main.query_one(DataTable), self.lines()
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
            wanted = self.plans.get(agent.name, {}).get("acceptance", []) if line.depth else []
            met = f"{len(agent.met)}/{len(wanted)} met · " if agent.met else ""
            return Text(met + clean(said or agent.stage), "dim")
        return Text(clean(agent.detail), "dim")

    def show(self, new: Sequence[Entry] = ()) -> None:
        """The selected row's details, and its activity in the panel below them."""
        line, main = self.current(), self.screen_stack[0]
        details, activity = main.query_one("#details", Static), main.query_one("#activity", Static)
        name = line.agent.name if line else None
        switched, self._shown = self._shown != name, name
        if switched:
            main.clear_selection()
        details.update(self.details(line) if line else "")
        if switched or any(entry.agent == name for entry in new):
            log = main.query_one("#log", VerticalScroll)
            following = switched or log.max_scroll_y - log.scroll_y <= 1
            activity.update(Text("\n").join(brief(entry) for entry in self.activity(name)[-HISTORY:]))
            if following and not main.selections:
                log.scroll_end(animate=False)

    def find(self, key: str | None) -> Line | None:
        """A row, whether or not the filter shows it."""
        return next((line for line in lines(self.status.agents) if line.key == key), None)

    def activity(self, name: str | None) -> list[Entry]:
        return [entry for entry in self.entries if entry.agent == name]

    def details(self, line: Line) -> Text:
        agent, parts = line.agent, []
        mark, style = icon(agent)
        state = "waiting for you" if agent.asking else word(agent.state)
        parts.append(Text.assemble((f"{mark} {agent.name}", "bold"), "  ", (state, style)))
        if plan := self.plans.get(agent.name) if line.depth else None:
            if title := visible(str(plan.get("title", ""))).strip():
                parts.append(Text(title, "bold"))
            parts.append(Text(visible(str(plan.get("goal", ""))).strip()))
            for number, item in enumerate(plan.get("acceptance", []), 1):
                met = number in agent.met
                parts.append(Text(f"  {'☑' if met else '☐'} {clean(item)}", "green" if met else "dim"))
        if agent.notes:
            parts.append(Text("reported by the agent:", "dim"))
            for note in agent.notes[-NOTES:]:
                at = time.strftime("%H:%M", time.localtime(note.time))
                parts.append(Text.assemble((f"  {at} ", "dim"), clean(note.text)))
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
        parts += [Text(f"session {clean(s.stage)}: {clean(s.id)}", "dim") for s in agent.sessions]
        if agent.state in {STOPPED, HELD} and (agent.reason or agent.outcome):
            parts.append(Text(clean(f"{agent.outcome or word(agent.state)}: {agent.reason}"), "red"))
        if agent.asking:
            parts.append(Text(f"◆ {clean(agent.request) or 'fac review'}   press r", "bold yellow"))
        return Text("\n").join(parts)

    # Keys

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key.value is not None:
            self.selected = str(event.row_key.value)
            self.show()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_open()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Keys of the list do nothing in a session."""
        return not (action in {"open", "next", "filter"} and isinstance(self.screen_stack[-1], Session))

    def action_open(self) -> None:
        if self.current():
            self.push_screen(Session(self.selected))

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)
        to_clipboard(text)
        count = text.count("\n") + 1
        self.notify(f"Copied {count} line{'s' * (count != 1)}.")

    def action_copy(self) -> None:
        """What is selected, or else the whole session of the agent."""
        if selected := self.screen.get_selected_text():
            self.copy_to_clipboard(selected)
        elif line := self.inspected():
            parts = [self.details(line), *(full(entry) for entry in self.activity(line.agent.name))]
            self.copy_to_clipboard("\n".join(part.plain for part in parts))

    def inspected(self) -> Line | None:
        return self.find(self.screen.key) if isinstance(self.screen, Session) else self.current()

    def action_chat(self) -> None:
        line = self.inspected()
        opens = [session for session in line.agent.sessions if session.open] if line else []
        if not opens:
            self.notify("There is no conversation to open here.")
        elif line.agent.state == RUNNING and self.status.running:
            self.notify("The agent is still working in it. Press w to follow, or r if it waits for you.")
        else:
            self.hand_over(self.command("chat", f"{line.agent.name}/{opens[-1].stage}"))

    def action_move(self, step: int) -> None:
        if isinstance(self.screen, Session):
            self.screen.query_one("#session").scroll_relative(y=step, animate=False)
            return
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

    def command(self, action: str, *arguments: str) -> list[str]:
        base = [sys.executable, "-m", "mickro_factory", "--home", str(self.home), action]
        return [*base, "--id", self.status.run_id, *arguments]

    def action_retry(self) -> None:
        """Run the selected task again on the next resume, after a second T. See fac retry."""
        line = self.inspected()
        each = next((parent for _, parent in self.status.walk() if line and line.agent in parent.tasks), None)
        if each is None:
            self.notify("Select a task to retry it.")
            return
        if self.status.running:
            self.notify("The run is running. Stop it first: Ctrl-C in its window.")
            return
        task, target = line.agent, f"{each.name}[{line.agent.name}]"
        if self._retrying != target:
            self._retrying = target
            users = sorted(dependents({t.name: t.needs for t in each.tasks}, task.name))
            again = f" and {', '.join(users)}, which depend on it" if users and task.outcome == "done" else ""
            self.notify(f"Press T again to run {task.name}{again} again on the next resume.")
            self.set_timer(5, lambda: setattr(self, "_retrying", None))
            return
        self._retrying = None
        result = subprocess.run(self.command("retry", target), capture_output=True, text=True, check=False)
        if result.returncode:
            self.notify(clean(result.stderr.strip().removeprefix("fac: ")), severity="error")
        else:
            self.notify(f"{task.name} runs again on the next resume. Press R to resume.")

    def action_resume(self) -> None:
        """Continue the run in a new terminal window, or in this one if no window can be opened."""
        if self.status.running:
            self.notify("The run is running.")
            return
        if self.status.result == "done":
            self.notify("The run has finished.")
            return
        if not (launch := self.directory / LAUNCH).exists():
            self.notify("This run was started from Python: run that script again.")
            return
        command = self.command("resume")
        if isinstance(DefaultTerminal.backend, NoTerminal):
            self.hand_over(command)
            return
        try:
            cwd = Path(json.loads(launch.read_text(encoding="utf-8"))["cwd"])
            DefaultTerminal.open(command, cwd=cwd, title=f"fac resume {self.status.run_id}")
        except TerminalError as exc:
            self.notify(str(exc), severity="error")
            return
        self.notify("Resuming in a new window.")

    def action_watch(self) -> None:
        if line := self.inspected():
            self.hand_over(self.command("watch", line.agent.name))

    def action_review(self) -> None:
        line = self.inspected()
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
