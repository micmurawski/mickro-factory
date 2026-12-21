"""Plain data passed between steps and written to the journal."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

DONE, REVISE, BLOCKED, EXHAUSTED, FAILED, INCOMPLETE = "done", "revise", "blocked", "exhausted", "failed", "incomplete"

# What agents may do without asking, for a whole run:
#   safe    what the recipe allows; anything else asks a person, or is refused when nobody is there
#   auto    the agent's own automatic review decides about the rest
#   unsafe  everything, with no checks
Permissions = Literal["safe", "auto", "unsafe"]
PERMISSIONS: tuple[Permissions, ...] = get_args(Permissions)


class RunStopped(Exception):
    """Ends the whole run early, keeping it resumable."""

    status = "stopped"


class BudgetExceeded(RunStopped):
    status = "budget"


class UsageLimitReached(RunStopped):
    """The account cannot run any agent for now."""

    status = "usage limit"


class TransientError(RuntimeError):
    """A network or service problem; the same turn may succeed later."""


def digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def slug(text: str, *extra: str) -> str:
    """A readable file/branch name that stays unique after replacing punctuation."""
    return f"{re.sub(r'[^A-Za-z0-9]+', '-', text).strip('-')[-60:].strip('-')}-{digest(text, *extra)[:8]}"


class Artifact(BaseModel):
    """An inline value, or an immutable snapshot of a file a step wrote (its source)."""

    kind: Literal["value", "file", "json"]
    value: Any = None
    path: str | None = None
    source: str | None = None

    def load(self) -> Any:
        if self.kind == "value" or (self.kind == "json" and self.value is not None):
            return self.value  # A file in another format keeps its parsed data here.
        text = Path(self.path).read_text(encoding="utf-8")
        return json.loads(text) if self.kind == "json" else text


class Session(BaseModel):
    """A harness conversation; `chat` reopens it interactively from `cwd`."""

    id: str
    key: str
    cwd: str
    chat: list[str] | None = None
    stop: list[str] | None = None  # ends a chat whose window was closed


class Outcome(BaseModel):
    status: str
    feedback: str = ""
    summary: str = ""
    artifacts: dict[str, Artifact] = Field(default_factory=dict)
    session: Session | None = None
    id: str = ""
