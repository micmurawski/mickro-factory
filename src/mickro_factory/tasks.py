"""Task graphs are data produced by a planner, so verify them before scheduling."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from graphlib import CycleError, TopologicalSorter

from pydantic import BaseModel, ConfigDict, Field


class Task(BaseModel):
    """Subclass to add fields. Unknown fields are errors: a misspelt depends_on must not vanish."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    goal: str = Field(min_length=1)
    acceptance: list[str] = Field(min_length=1)
    depends_on: list[str] = []


def task_problems(tasks: Sequence[Task]) -> list[str]:
    """Everything that makes this graph unschedulable; empty when it is valid."""
    if not tasks:
        return ["no tasks were produced"]
    counts = Counter(task.id for task in tasks)
    found = [f"duplicate task id: {id}" for id, count in counts.items() if count > 1]
    found += [f"{t.id} depends on unknown task {d}" for t in tasks for d in t.depends_on if d not in counts]
    try:
        TopologicalSorter({task.id: task.depends_on for task in tasks}).prepare()
    except CycleError as exc:
        found.append("circular dependency: " + " -> ".join(reversed(exc.args[1])))
    return found
