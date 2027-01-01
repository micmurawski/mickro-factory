import asyncio
import subprocess
from pathlib import Path

import pytest

from mickro_factory import Reply, Scripted, Step
from mickro_factory.review import pending


@pytest.fixture(autouse=True)
def no_harness_from_the_shell(monkeypatch):
    """The recipes read MF_HARNESS; the tests must not pick up the shell's."""
    monkeypatch.delenv("MF_HARNESS", raising=False)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    (path / "base.txt").write_text("base\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=path, check=True)
    return path


class Person:
    """A terminal whose user answers immediately. answer(request) -> (status, feedback)."""

    def __init__(self, answer):
        self.answer = answer
        self.seen = []

    def open(self, command, *, cwd, title):
        home, run_id, path = Path(command[-5]), command[-2], command[-1]
        ticket = next(t for t in pending(home, run_id) if t.request.path == path)
        self.seen.append(ticket.request)
        ticket.decide(*self.answer(ticket.request))


@pytest.fixture
def go(tmp_path):
    """Run a flow in a plain directory unless told otherwise."""

    def run(flow, inputs=None, **options):
        work = tmp_path / "work"
        work.mkdir(exist_ok=True)
        options = {"workspace": work, "isolate": False, "home": tmp_path / "home", "run_id": "r1", **options}
        return asyncio.run(asyncio.wait_for(flow.run(inputs, **options), 60))

    return run


class Agent:
    """Scripted replies in order; the last one repeats. Records every turn."""

    def __init__(self, *replies):
        self.replies = list(replies) or ["done"]
        self.turns = []

    def __call__(self, turn):
        self.turns.append(turn)
        reply = self.replies[min(len(self.turns), len(self.replies)) - 1]
        if callable(reply):
            reply = reply(turn)
        return reply if isinstance(reply, Reply) else Reply(reply, feedback=f"feedback {len(self.turns)}")


def step(name, *replies, **options):
    agent = Agent(*replies)
    unit = Step(name, Scripted(agent), f"Do {name}", **options)
    return unit, agent
