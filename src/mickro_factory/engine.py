"""State of one execution, and the scope each unit sees."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from . import git
from .activity import ActivityLog, Kind
from .journal import Journal
from .models import FAILED, Artifact, BudgetExceeded, Outcome, Permissions, RunStopped, digest, slug
from .process import Leash
from .progress import Progress, tokens
from .review import Desk
from .sandbox import Host, Launcher, Room, Sandbox


class Run:
    def __init__(
        self,
        id: str,
        directory: Path,
        journal: Journal,
        desk: Desk,
        progress: Progress,
        *,
        budget_usd: float | None = None,
        budget_tokens: int | None = None,
        specs: dict | None = None,
        sandbox: Sandbox | None = None,
        repository: Path | None = None,
        permissions: Permissions = "safe",
    ):
        self.id = id
        self.directory = directory
        self.journal = journal
        self.desk = desk
        self.progress = progress
        self.activity = ActivityLog(directory / "activity.jsonl")
        self.budget_usd = budget_usd
        self.budget_tokens = budget_tokens
        self.specs = specs or {}  # artifact name -> declared output, for re-reading after a review
        self.sandbox = sandbox or Host()  # for units that do not choose one
        self.repository = repository  # .git directory shared by all worktrees
        self.permissions = permissions
        self.label = digest(str(directory))
        self.leash = Leash(directory / "agents.lock")
        self.artifacts = directory / "artifacts"
        self.artifacts.mkdir(exist_ok=True)
        self.sessions: dict[str, str] = {}
        self.locks: dict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    def check_budget(self) -> None:
        if self.budget_usd is not None and self.journal.spent >= self.budget_usd:
            raise BudgetExceeded(f"Spent ${self.journal.spent:.2f} of ${self.budget_usd:.2f}")
        if self.budget_tokens is not None and self.journal.tokens >= self.budget_tokens:
            raise BudgetExceeded(f"Used {tokens(self.journal.tokens)} of {tokens(self.budget_tokens)} tokens")

    def report(self, scope: Scope, kind: Kind, text: str = "") -> None:
        agent, stage = self.progress.where(scope.path)
        self.activity.add(agent, stage, scope.path, kind, text)

    def spend(self, scope: Scope, usd: float | None, used: int = 0) -> None:
        """Count a turn: dollars when its price is known (usd is None when it is not), and tokens."""
        if usd or used:
            self.journal.emit("cost", path=scope.path, usd=usd or 0.0, tokens=used, priced=usd is not None)
            self.progress.cost(scope.path, usd or 0.0, used, priced=usd is not None)

    async def record(self, scope: Scope, work: Callable[[], Awaitable[Outcome]]) -> Outcome:
        """Replay a finished step, or do it and record how it ended."""
        outcome = self.journal.replay(scope.path, scope.cause, reviewing=scope.reviewing)
        if outcome is None:
            self.journal.emit("step_start", path=scope.path, cause=scope.cause)
            self.progress.live(scope.path)
            self.report(scope, "start")
            try:
                outcome = await work()
            except RunStopped:
                raise
            except TimeoutError:
                outcome = Outcome(status=FAILED, feedback="Timed out")
            except Exception as exc:  # noqa: BLE001 - A failed step is an outcome the flow can route.
                outcome = Outcome(status=FAILED, feedback=f"{type(exc).__name__}: {exc}")
            outcome = outcome.model_copy(update={"id": uuid4().hex})
            self.report(scope, "end", f"{outcome.status}\n{outcome.summary or outcome.feedback}".strip())
            self.journal.emit("step_end", path=scope.path, cause=scope.cause, outcome=outcome.model_dump(mode="json"))
        if outcome.session:
            self.sessions[outcome.session.key] = outcome.session.id
        return outcome


@dataclass(frozen=True)
class Scope:
    run: Run
    workspace: Path
    path: str = ""  # unique per attempt: build/execute#2
    session: str = ""  # shared by attempts that continue one conversation: build/execute
    target: Path | None = None  # worktree that Merge integrates into
    base: str | None = None  # commit the run started from
    artifacts: Mapping[str, Artifact] = field(default_factory=dict)
    subject: Outcome | None = None  # what just happened; for a reviewer, the work under review
    feedback: str = ""
    cause: str = ""
    reviewing: bool = False

    def child(self, name: str, session: str, **changes) -> Scope:
        def join(prefix: str, part: str) -> str:
            return f"{prefix}/{part}" if prefix else part

        return replace(self, path=join(self.path, name), session=join(self.session, session), **changes)

    def launcher(self, sandbox: Sandbox | None, key: str, *, agent: bool = False) -> Launcher:
        """`key` names the conversation whose home directory is used."""
        run = self.run
        shared = (run.artifacts, *([run.repository] if run.repository else []))
        room = Room(run.label, self.workspace, run.directory / "homes" / slug(key), shared)
        return Launcher(sandbox or run.sandbox, room, run.leash, agent)

    async def diff_base(self) -> str | None:
        """The commit that this workspace's changes should be compared with."""
        if self.target is not None:
            return await git.merge_base(self.workspace, await git.head(self.target))
        return self.base
