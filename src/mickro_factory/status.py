"""The current state of a run, published as a file for other terminals."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Iterator, Mapping
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ValidationError

FILE = "status.json"
PLANS = "plans"  # one file per each(), with the tasks it was given


class AgentStatus(BaseModel):
    """A step of the flow, or one task of an each()."""

    name: str
    state: str
    stage: str = ""
    detail: str = ""
    round: tuple[int, int] | None = None
    seconds: float = 0.0
    since: float | None = None  # when the current work started, if it is running
    cost: float = 0.0
    tokens: int = 0
    unpriced: bool = False  # some of its turns have no known price
    asking: bool = False
    request: str = ""  # the command that answers what it is asking
    needs: list[str] = []  # the tasks it depends on
    stages: list[str] = []  # the steps it goes through, in order
    outcome: str | None = None  # how it ended: done, failed, exhausted, blocked, ...
    reason: str = ""  # one line on why it did not finish
    began: float | None = None  # wall clock, when it first started
    ended: float | None = None  # wall clock, when it stopped
    concurrency: int = 0  # how many of its tasks may run at once
    tasks: list[AgentStatus] = []

    def walk(self, depth: int = 0) -> Iterator[tuple[int, AgentStatus]]:
        yield depth, self
        for task in self.tasks:
            yield from task.walk(depth + 1)

    @property
    def elapsed(self) -> float:
        return self.seconds + (time.time() - self.since if self.since else 0)


class RunStatus(BaseModel):
    run_id: str
    flow: str
    pid: int
    active: bool
    started: float
    updated: float
    spent: float = 0.0
    tokens: int = 0
    unpriced: bool = False
    budget: float | None = None
    budget_tokens: int | None = None
    result: str | None = None
    agents: list[AgentStatus] = []

    def walk(self) -> Iterator[tuple[int, AgentStatus]]:
        for agent in self.agents:
            yield from agent.walk()

    @property
    def running(self) -> bool:
        return self.active and _alive(self.pid)

    @property
    def state(self) -> str:
        if self.result:
            return self.result
        if not self.running:
            return "interrupted"
        return "waiting for you" if any(agent.asking for _, agent in self.walk()) else "running"

    def save(self, directory: Path) -> None:
        _write(directory / FILE, self.model_dump_json())


class Plan(BaseModel):
    """The tasks an each() was given; written once, so status.json stays small."""

    path: str
    concurrency: int = 0
    stages: list[str] = []
    tasks: list[dict] = []

    def save(self, directory: Path) -> None:
        folder, name = directory / PLANS, re.sub(r"[^A-Za-z0-9_-]+", "-", self.path).strip("-") or "each"
        folder.mkdir(exist_ok=True)
        _write(folder / f"{name}.json", self.model_dump_json())


def plans(directory: Path) -> list[Plan]:
    found = []
    for file in sorted((directory / PLANS).glob("*.json")):
        try:
            found.append(Plan.model_validate_json(file.read_text(encoding="utf-8")))
        except (OSError, ValidationError):
            continue
    return found


def _write(path: Path, text: str) -> None:
    """Readers never see half a file."""
    temporary = path.with_name(f".{path.name}.{uuid4().hex}")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def depths(needs: Mapping[str, Iterable[str]]) -> dict[str, int]:
    """How many dependencies deep each task is: 0 for those that need nothing."""
    graph = {name: [other for other in wanted if other in needs] for name, wanted in needs.items()}
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError:
        return dict.fromkeys(graph, 0)
    found: dict[str, int] = {}
    for name in order:
        found[name] = 1 + max((found[other] for other in graph[name]), default=-1)
    return found


def dependents(needs: Mapping[str, Iterable[str]], name: str) -> set[str]:
    """Every task that waits for this one, directly or through others."""
    found, todo = set(), [name]
    while todo:
        current = todo.pop()
        for other, wanted in needs.items():
            if current in wanted and other not in found:
                found.add(other)
                todo.append(other)
    return found - {name}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def load(directory: Path) -> RunStatus | None:
    try:
        return RunStatus.model_validate_json((directory / FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValidationError):
        return _from_journal(directory)


def _from_journal(directory: Path) -> RunStatus | None:
    """Runs made before status files existed, without their agents."""
    path, events = directory / "journal.jsonl", []
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if not events:
        return None
    return RunStatus(
        run_id=directory.name,
        flow=events[0].get("flow", "?"),
        pid=0,
        active=False,
        started=path.stat().st_birthtime if hasattr(path.stat(), "st_birthtime") else path.stat().st_mtime,
        updated=path.stat().st_mtime,
        spent=sum(event["usd"] for event in events if event["kind"] == "cost"),
        tokens=sum(event.get("tokens", 0) for event in events if event["kind"] == "cost"),
        unpriced=any(not event.get("priced", True) for event in events if event["kind"] == "cost"),
        result=events[-1]["status"] if events[-1]["kind"] == "run_end" else None,
    )


def load_all(home: Path) -> list[RunStatus]:
    """Every run, the most recently active first."""
    runs = [status for path in (home / "runs").glob("*") if (status := load(path))]
    return sorted(runs, key=lambda run: (run.running, run.updated), reverse=True)
