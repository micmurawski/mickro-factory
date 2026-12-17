"""What agents and checks are doing, recorded so any terminal can follow or look back."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

LIMIT = 4000  # Characters kept per entry; tool results can be whole files.

Kind = Literal["start", "prompt", "text", "tool", "result", "output", "note", "end"]


class Entry(BaseModel):
    time: float
    agent: str  # the name shown in the progress display: a step, or a task of each()
    stage: str
    path: str
    kind: Kind
    text: str = ""


class ActivityLog:
    """Written by the one process that owns the run."""

    def __init__(self, file: Path):
        self._file = file.open("a", encoding="utf-8")

    def add(self, agent: str, stage: str, path: str, kind: Kind, text: str) -> None:
        if len(text) > LIMIT:
            text = f"{text[:LIMIT]}\n… {len(text) - LIMIT} more characters"
        entry = Entry(time=time.time(), agent=agent, stage=stage, path=path, kind=kind, text=text)
        self._file.write(entry.model_dump_json() + "\n")
        self._file.flush()

    def close(self) -> None:
        self._file.close()


class ActivityReader:
    """Returns entries added since the previous call."""

    def __init__(self, file: Path):
        self._path = file
        self._offset = 0

    def new(self) -> Iterator[Entry]:
        if not self._path.exists():
            return
        with self._path.open("rb") as file:
            file.seek(self._offset)
            for line in file:
                if not line.endswith(b"\n"):
                    break  # Still being written.
                self._offset += len(line)
                try:
                    yield Entry.model_validate(json.loads(line))
                except ValueError:
                    continue  # A crash can leave one damaged line in the middle.
