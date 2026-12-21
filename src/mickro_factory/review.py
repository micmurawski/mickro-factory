"""Requests for a person, stored as files so they survive the orchestrator and a reboot."""

from __future__ import annotations

import asyncio
import os
import shlex
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from .models import slug
from .progress import Progress
from .terminal import Terminal, TerminalError

POLL_SECONDS = 0.25
STARTUP_GRACE = 20.0  # How long a new window may take to report that it is open.


def default_home() -> Path:
    return Path(os.environ.get("MICKRO_FACTORY_HOME", "~/.mickro-factory")).expanduser()


class Request(BaseModel):
    run_id: str
    path: str
    agent: str = ""
    cause: str
    kind: Literal["review", "interactive"]
    instructions: str = ""
    context: str = ""
    workspace: str
    base: str | None = None
    files: dict[str, str] = Field(default_factory=dict)
    chat: list[str] | None = None
    chat_cwd: str | None = None
    start: list[str] | None = None
    stop: list[str] | None = None
    created: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class Decision(BaseModel):
    status: str
    feedback: str = ""


class Ticket:
    """The files belonging to one request: the request, its decision and window markers."""

    def __init__(self, file: Path):
        self.file = file
        self.request = Request.model_validate_json(file.read_text(encoding="utf-8"))

    def _side(self, name: str) -> Path:
        return self.file.with_suffix(f".{name}")

    @classmethod
    def create(cls, directory: Path, request: Request) -> Ticket:
        file = directory / f"{slug(request.path, request.cause)}.request"
        if not file.exists():
            directory.mkdir(parents=True, exist_ok=True)
            _write(file, request.model_dump_json(indent=2))
            return cls(file)
        ticket = cls(file)
        if ticket.decision is None:
            ticket._update_commands(request)
        return ticket

    def _update_commands(self, request: Request) -> None:
        """A resumed run may start conversations differently, e.g. with other permissions."""
        old = self.request
        new = old.model_copy(update={"start": request.start, "chat": request.chat, "stop": request.stop})
        if new == old:
            return
        times = self.file.stat()  # when it was first asked; a finished conversation is recognised by it
        temporary = self.file.with_name(f".{self.file.name}.{uuid4().hex}")
        temporary.write_text(new.model_dump_json(indent=2), encoding="utf-8")
        os.utime(temporary, ns=(times.st_atime_ns, times.st_mtime_ns))
        temporary.replace(self.file)
        self.request = new

    @property
    def decision(self) -> Decision | None:
        path = self._side("decision")
        return Decision.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None

    def decide(self, status: str, feedback: str = "") -> None:
        """Record the answer once; FileExistsError if someone already answered."""
        _write(self._side("decision"), Decision(status=status, feedback=feedback).model_dump_json())

    @property
    def started(self) -> bool:
        return self._side("started").exists()

    def mark_started(self) -> None:
        self._side("started").touch()

    def mark_open(self) -> None:
        self._side("pid").write_text(str(os.getpid()))

    @property
    def window(self) -> Literal["unseen", "open", "closed"]:
        try:
            os.kill(int(self._side("pid").read_text()), 0)
        except FileNotFoundError:
            return "unseen"
        except (ProcessLookupError, ValueError):
            return "closed"
        except PermissionError:
            pass
        return "open"


def _write(path: Path, text: str) -> None:
    """Publish a complete file atomically, refusing to replace an existing one."""
    temporary = path.with_name(f".{path.name}.{uuid4().hex}")
    temporary.write_text(text, encoding="utf-8")
    try:
        os.link(temporary, path)
    finally:
        temporary.unlink()


def pending(home: Path | None = None, run_id: str | None = None) -> list[Ticket]:
    root = (home or default_home()) / "runs"
    tickets = [Ticket(file) for file in root.glob("*/reviews/*.request")]
    return sorted(
        (t for t in tickets if t.decision is None and run_id in (None, t.request.run_id)),
        key=lambda ticket: ticket.request.created,
    )


class Desk:
    """Waits for decisions, showing one window at a time."""

    def __init__(self, home: Path, directory: Path, terminal: Terminal, progress: Progress):
        self.home = home
        self.directory = directory
        self.terminal = terminal
        self.progress = progress
        self._current: Ticket | None = None
        self._opened = 0.0

    def _busy(self) -> bool:
        ticket = self._current
        if ticket is None or ticket.decision is not None:
            return False
        state = ticket.window
        return state == "open" or (state == "unseen" and time.monotonic() - self._opened < STARTUP_GRACE)

    async def ask(self, request: Request) -> Decision:
        request = request.model_copy(update={"agent": self.progress.where(request.path)[0]})
        ticket = Ticket.create(self.directory, request)
        if decision := ticket.decision:
            return decision
        # After a restart, the window of the earlier attempt may still be open.
        shown = ticket.window == "open"
        if shown:
            self._current = ticket
        # The home directory matters only when it is not where the command looks anyway.
        options = [] if self.home == default_home().resolve() else ["--home", str(self.home)]
        command = shlex.join(["fac", *options, "review", "--id", request.run_id, request.agent])
        self.progress.asking(request.path, command)
        try:
            while (decision := ticket.decision) is None:
                if not shown and not self._busy():
                    shown = True
                    await self._show(ticket)
                await asyncio.sleep(POLL_SECONDS)
        finally:
            self.progress.answered(request.path)
        return decision

    async def _show(self, ticket: Ticket) -> None:
        request = ticket.request
        self._current, self._opened = ticket, time.monotonic()
        arguments = ["--home", str(self.home), "review", "--id", request.run_id, request.path]
        # Terminal apps start with a minimal PATH, which may not contain the harness.
        path = os.environ.get("PATH", os.defpath)
        command = ["/usr/bin/env", f"PATH={path}", sys.executable, "-m", "mickro_factory", *arguments]
        try:
            await asyncio.to_thread(
                self.terminal.open, command, cwd=Path(request.workspace), title=f"Review {request.path}"
            )
        except TerminalError as exc:
            self._current = None
            self.progress.message(f"Could not open a window ({exc}). Use the command shown.")
