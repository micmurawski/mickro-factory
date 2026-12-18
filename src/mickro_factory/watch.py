"""Follow what agents do, from any terminal."""

from __future__ import annotations

import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.text import Text

from .activity import ActivityReader, Entry
from .progress import FINISHED, HELD, ICONS, RUNNING, STOPPED, WAITING, clean, clock, money
from .status import AgentStatus, RunStatus, load
from .terminal import DefaultTerminal, NoTerminal, TerminalError

POLL_SECONDS = 0.3
PREVIEW = {"prompt": 6, "result": 5}  # lines shown of long entries
STYLES = {"prompt": "dim", "text": "", "tool": "cyan", "result": "dim", "output": "dim", "note": "yellow"}
MARKS = {"prompt": "»", "text": "●", "tool": "▸", "result": "⎿", "output": " ", "note": "◆"}


def visible(text: str) -> str:
    """Keep lines, drop anything that could control the terminal."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text).expandtabs(4)


def word(state: str) -> str:
    return {FINISHED: "done", HELD: "blocked"}.get(state, state)


def matches(entry: Entry, wanted: str) -> bool:
    """`subtract` is everything that agent does; `subtract/review` is one stage."""
    return wanted in (entry.agent, f"{entry.agent}/{entry.stage}")


class Printer:
    def __init__(self, console: Console):
        self.console = console
        self._path: str | None = None

    def show(self, entry: Entry) -> None:
        if entry.path != self._path:
            self._path = entry.path
            number = re.search(r"#(\d+)$", entry.path)
            title = entry.agent if entry.agent == entry.stage else f"{entry.agent} › {entry.stage}"
            title += f"  round {number[1]}" if number else ""
            at = time.strftime("%H:%M:%S", time.localtime(entry.time))
            self.console.print()
            self.console.rule(Text(f"{clean(title)}  {at}", "bold"), align="left", style="dim")
        if entry.kind == "start":
            return
        lines = visible(entry.text).splitlines() or [""]
        if entry.kind == "end":
            done = lines[0] == "done"
            self._block("✓" if done else "✗", lines, "green" if done else "red")
            return
        limit = PREVIEW.get(entry.kind, len(lines))
        if len(lines) > limit:
            lines = [*lines[:limit], f"… {len(lines) - limit} more lines"]
        self._block(MARKS[entry.kind], lines, STYLES[entry.kind])

    def _block(self, mark: str, lines: list[str], style: str) -> None:
        grid = Table.grid(padding=(0, 1))
        grid.add_row(Text(mark, style), Text("\n".join(lines), style))
        self.console.print(grid)


def find(status: RunStatus, name: str) -> AgentStatus | None:
    agent = name.split("/")[0]
    return next((row for _, row in status.walk() if row.name == agent), None)


def follow(directory: Path, agent: str, console: Console, *, linger: float = 0) -> int:
    """Print an agent's history, then its activity until it ends."""
    reader, printer, shown = ActivityReader(directory / "activity.jsonl"), Printer(console), False
    while True:
        status = load(directory)  # Read before the log, so nothing is missed when it has just ended.
        for entry in reader.new():
            if matches(entry, agent):
                printer.show(entry)
                shown = True
        row = find(status, agent)
        if not status.running or row is None or row.state not in {WAITING, RUNNING}:
            break
        time.sleep(POLL_SECONDS)
    if row and row.state == RUNNING:
        state = status.state  # The run stopped while this agent was working.
    else:
        state = word(row.state) if row else "unknown"
    if not shown:
        console.print(Text(f"{agent} has no recorded activity.", "dim"))
    console.print(Text(f"\n{agent}: {state}", "bold"))
    time.sleep(linger)
    return 0


def follow_all(directory: Path, command: Callable[[str], list[str]], console: Console) -> int:
    """Open a tab for every agent as it starts, until the run ends or Ctrl-C."""
    terminal = DefaultTerminal.backend
    if isinstance(terminal, NoTerminal):
        console.print("No supported terminal app was found. Run `fac watch AGENT` in separate terminals.")
        return 1
    open_tab = getattr(terminal, "open_tab", terminal.open)
    opened: set[str] = set()
    console.print(
        "Opening a tab for each agent as it starts. Tabs close when their agent ends. Press Ctrl-C to stop opening more."
    )
    while (status := load(directory)).running:
        active = {row.name for _, row in status.walk() if row.state == RUNNING and not row.tasks and not row.asking}
        for name in sorted(active - opened):
            try:
                open_tab(command(name), cwd=directory, title=name)
            except TerminalError as exc:
                console.print(Text(f"Could not open a tab: {clean(exc)}", "red"))
                return 1
            console.print(f"  {name}", markup=False)
        opened = (opened | active) - {row.name for _, row in status.walk() if row.state in {FINISHED, STOPPED}}
        time.sleep(POLL_SECONDS)
    if not opened:
        console.print(f"Run {status.run_id} is not running ({status.state}).")
    return 0


def choose(status: RunStatus, console: Console) -> str | None:
    """Ask which agent to follow."""
    rows = [row for _, row in status.walk() if not row.tasks and (row.state != WAITING or status.running)]
    if not rows or not sys.stdin.isatty():
        console.print("Name an agent: fac watch AGENT. See: fac list agents")
        return None
    for number, row in enumerate(rows, 1):
        icon, style = ICONS.get(row.state, ("○", "dim"))
        console.print(Text.assemble(f"{number:>3}  ", (icon, style), f" {row.name}  ", (row.stage, "dim")))
    answer = input("Agent: ").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(rows):
        return rows[int(answer) - 1].name
    return answer or None


def _table(*columns: tuple[str, str]) -> Table:
    table = Table(box=None, pad_edge=False, padding=(0, 3, 0, 0), header_style="dim")
    for name, justify in columns:
        table.add_column(name, justify=justify, no_wrap=name != "", overflow="ellipsis")
    return table


def show_runs(runs: list[RunStatus], console: Console) -> None:
    table = _table(("ID", "left"), ("FLOW", "left"), ("STATE", "left"), ("STARTED", "left"), ("COST", "right"))
    for run in runs:
        style = {"done": "green", "running": "cyan", "waiting for you": "yellow"}.get(run.state, "red")
        started = time.strftime("%d %b %H:%M", time.localtime(run.started))
        table.add_row(
            run.run_id, clean(run.flow), Text(run.state, style), started, money(run.spent, run.tokens, run.unpriced)
        )
    console.print(table if runs else "No runs yet.")


def show_agents(status: RunStatus, console: Console) -> None:
    console.print(Text.assemble((status.flow, "bold"), (f"  {status.run_id}  {status.state}", "dim")))
    if not status.agents:
        console.print("This run was made before agents were recorded.")
        return
    columns = ("AGENT", "left"), ("STATE", "left"), ("STAGE", "left"), ("ROUND", "left"), ("TIME", "right")
    table = _table(*columns, ("COST", "right"))
    for depth, row in status.walk():
        stopped = row.state == RUNNING and not status.running
        state = "waiting for you" if row.asking else "interrupted" if stopped else word(row.state)
        style = "yellow" if row.asking else "red" if stopped else ICONS.get(row.state, ("", ""))[1]
        table.add_row(
            "  " * depth + row.name,
            Text(state, style),
            Text(clean(row.stage if row.state == RUNNING else row.detail), "dim"),
            f"{row.round[0]}/{row.round[1]}" if row.round else "",
            clock(row.seconds if stopped else row.elapsed) if row.elapsed or row.since else "",
            money(row.cost, row.tokens, row.unpriced, blank=True),
        )
    console.print(table)
