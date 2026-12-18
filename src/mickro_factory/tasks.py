"""Task graphs are data produced by a planner, so verify them before scheduling."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any, get_origin

from pydantic import BaseModel, ConfigDict, Field, ValidationError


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


_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^##\s+(.*?)\s*#*\s*$")
_FIELD = re.compile(r"^\*\*([^*]+?)(?::\*\*|\*\*:)\s*(.*?)\s*$")
_BULLET = re.compile(r"^[-*+]\s+(.*?)\s*$")
_NONE = {"", "none", "-", "—", "n/a"}


def _label(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _is_list(annotation: Any) -> bool:
    return annotation in (list, tuple, set, frozenset) or get_origin(annotation) in (list, tuple, set, frozenset)


@dataclass(frozen=True)
class MarkdownTasks:
    """Reads a task list written for people: one `## <id>` section per task.

        ## parser

        Parse the config file. Any text that is not a field is the goal.

        **Acceptance:**
        - tests pass

        **Depends on:** none

    Fields are the model's other fields, labelled in bold. A list field takes bullets or
    comma-separated text. Text before the first `##` heading is ignored.
    """

    model: type[Task] = Task

    def __call__(self, text: str) -> list[dict[str, Any]]:
        fields = {_label(name).lower(): name for name in self.model.model_fields if name not in ("id", "goal")}
        tasks: list[dict[str, Any]] = []
        problems: list[str] = []
        goal: list[str] = []
        values: dict[str, list[str]] = {}
        inline: dict[str, str] = {}
        current: str | None = None  # the field that bullets belong to
        fenced = False

        def close() -> None:
            if not tasks:
                return
            task = tasks[-1]
            task["goal"] = "\n".join(goal).strip()
            for name, items in values.items():
                if _is_list(self.model.model_fields[name].annotation):
                    split = [] if inline[name].lower() in _NONE else [i.strip() for i in inline[name].split(",")]
                    task[name] = [item for item in split if item] + items
                elif items:
                    problems.append(f"## {task['id']}: {_label(name)} takes one value, not a list")
                else:
                    task[name] = inline[name]

        for line in text.splitlines():
            if _FENCE.match(line):
                fenced = not fenced
            heading = None if fenced else _HEADING.match(line)
            if heading and not line.startswith("###"):
                close()
                tasks.append({"id": heading[1].strip().strip("`")})
                goal, values, inline, current = [], {}, {}, None
                continue
            if not tasks:
                continue
            field_match = None if fenced else _FIELD.match(line)
            if field_match:
                label = " ".join(field_match[1].split()).lower()
                if label not in fields:
                    known = ", ".join(f"**{_label(name)}:**" for name in fields.values())
                    problems.append(f"## {tasks[-1]['id']}: unknown field **{field_match[1]}:** (known: {known})")
                    current = None
                elif (name := fields[label]) in values:
                    problems.append(f"## {tasks[-1]['id']}: **{field_match[1]}:** appears twice")
                    current = None
                else:
                    values[name], inline[name], current = [], field_match[2], name
                continue
            bullet = None if fenced else _BULLET.match(line)
            if current and bullet:
                values[current].append(bullet[1])
            elif current and values[current] and line[:1].isspace() and line.strip():
                values[current][-1] += " " + line.strip()  # a bullet wrapped onto the next line
            elif current and not line.strip():
                pass
            else:
                current = None
                goal.append(line)
        close()

        for task in tasks:
            try:
                self.model.model_validate(task)
            except ValidationError as exc:
                for error in exc.errors():
                    where = ".".join(map(str, error["loc"]))
                    if where == "goal":
                        problems.append(f"## {task['id']}: there is no goal text under the heading")
                    elif where == "id":
                        problems.append(f"## {task['id']}: ids use lowercase letters, digits and dashes")
                    elif error["type"] == "missing":
                        problems.append(f"## {task['id']}: missing **{_label(where)}:**")
                    else:
                        problems.append(f"## {task['id']}: {_label(where)}: {error['msg']}")
        if problems:
            raise ValueError("\n".join(problems))
        return tasks

    def describe(self) -> str:
        """The format, as told to the agent that writes the file."""
        lines = ["## <id>", "", "<the goal: what to do, in one or more paragraphs>"]
        for name, info in self.model.model_fields.items():
            if name in ("id", "goal"):
                continue
            label = f"**{_label(name)}:**" + ("" if info.is_required() else " (optional)")
            if name == "depends_on":
                lines += ["", f"{label} <none, or the ids of tasks to finish first, separated by commas>"]
            elif _is_list(info.annotation):
                lines += ["", label, "- <one item per bullet>"]
            else:
                lines += ["", f"{label} <value>"]
        return (
            "Markdown, one section per task:\n\n" + "\n".join(lines) + "\n\nIds use lowercase letters, digits and"
            " dashes. Text before the first ## heading is ignored, so you may start with a title and an overview."
        )
