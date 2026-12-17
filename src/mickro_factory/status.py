"""The current state of a run, published as a file for other terminals."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ValidationError

FILE = "status.json"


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
    asking: bool = False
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
        temporary = directory / f".{FILE}.{uuid4().hex}"
        temporary.write_text(self.model_dump_json(), encoding="utf-8")
        temporary.replace(directory / FILE)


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
        result=events[-1]["status"] if events[-1]["kind"] == "run_end" else None,
    )


def load_all(home: Path) -> list[RunStatus]:
    """Every run, the most recently active first."""
    runs = [status for path in (home / "runs").glob("*") if (status := load(path))]
    return sorted(runs, key=lambda run: (run.running, run.updated), reverse=True)
