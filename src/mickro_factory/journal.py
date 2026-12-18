"""Append-only run history. Resuming replays recorded outcomes instead of repeating work."""

from __future__ import annotations

import fcntl
import json
import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from .models import DONE, FAILED, REVISE, Outcome


class RunActive(RuntimeError):
    """Another process is running this run."""


class Journal:
    """One writer per run directory, enforced with a file lock."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self._lock = (directory / "run.lock").open("w")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lock.close()
            raise RunActive(f"Run {directory.name} is already active in another process") from exc
        path = directory / "journal.jsonl"
        self.start: dict | None = None
        self.spent = 0.0  # dollars, of the turns whose price is known
        self.tokens = 0
        self.unpriced = False  # some turns used tokens of an unknown price
        self._ended: dict[tuple[str, str], Outcome] = {}
        self._times: Counter[tuple[str, str]] = Counter()
        self._started: set[tuple[str, str]] = set()
        self._causes: set[str] = set()
        self._sessions: dict[tuple[str, str], str] = {}
        try:
            data = path.read_bytes() if path.exists() else b""
            complete = data[: data.rfind(b"\n") + 1]  # A crash can leave one torn line.
            for line in complete.splitlines():
                event = json.loads(line)
                self._apply(event)
                if event["kind"] == "step_start":
                    self._started.add((event["path"], event["cause"]))
            self._file = path.open("ab")
            self._file.truncate(len(complete))
        except BaseException:
            self._lock.close()
            raise

    def _apply(self, event: dict) -> None:
        kind = event["kind"]
        if kind == "run_start":
            self.start = event
        elif kind == "session":
            self._sessions[event["path"], event["cause"]] = event["id"]
        elif kind == "cost":
            self.spent += event["usd"]
            self.tokens += event.get("tokens", 0)
            self.unpriced = self.unpriced or not event.get("priced", True)
        elif kind in {"step_start", "step_end"}:
            key = event["path"], event["cause"]
            self._causes.add(event["cause"])
            if kind == "step_end":
                self._times[key] += 1
                self._ended[key] = Outcome.model_validate(event["outcome"])

    def emit(self, kind: str, **data) -> None:
        event = {"kind": kind, "time": datetime.now(UTC).isoformat(), **data}
        self._file.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
        self._file.flush()
        os.fsync(self._file.fileno())
        self._apply(event)

    def replay(self, path: str, cause: str, *, reviewing: bool = False) -> Outcome | None:
        """The recorded outcome of this step for this exact history.

        `cause` is the outcome that led here, so redoing a step also invalidates
        everything after it. A step that ended the run without success is tried again,
        since something may have been fixed; not if the flow moved on from it, or if it
        is a review that asked for changes, which is a result.
        """
        outcome = self._ended.get((path, cause))
        if outcome is None or outcome.status == DONE or outcome.id in self._causes:
            return outcome
        return outcome if reviewing and outcome.status == REVISE else None

    def times(self, path: str, cause: str) -> int:
        """How often this step already ended, so that a person is asked again rather than once."""
        return self._times[path, cause]

    def interrupted(self, path: str, cause: str) -> bool:
        """Whether a previous process started this step and never finished it."""
        return (path, cause) in self._started and (path, cause) not in self._ended

    def unfinished_session(self, path: str, cause: str) -> str | None:
        """The conversation of an attempt at this step that was interrupted or failed."""
        ended = self._ended.get((path, cause))
        return self._sessions.get((path, cause)) if ended is None or ended.status == FAILED else None

    def began_inside(self, path: str) -> bool:
        """Whether a previous process started any task of this each()."""
        return any(started.startswith(f"{path}[") for started, _ in self._started)

    def close(self) -> None:
        self._file.close()
        self._lock.close()
