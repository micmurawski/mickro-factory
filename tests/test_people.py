import asyncio
import os
import shlex
import subprocess
from pathlib import Path

import pytest
from conftest import step

from mickro_factory import (
    Claude,
    DefaultTerminal,
    Flow,
    Ghostty,
    Human,
    NoTerminal,
    Scripted,
    Step,
    TerminalError,
    Turn,
)
from mickro_factory import review as review_module
from mickro_factory.cli import main
from mickro_factory.process import Leash
from mickro_factory.progress import Progress
from mickro_factory.review import Desk, Request, Ticket, pending
from mickro_factory.sandbox import Host, Launcher, Room


class Silent:
    def __init__(self):
        self.opened = []

    def open(self, command, *, cwd, title):
        self.opened.append(command[-1])


def request(path="approve", **options):
    return Request(**{"run_id": "r1", "path": path, "cause": "c", "kind": "review", "workspace": "/", **options})


def ticket(home, **options):
    return Ticket.create(home / "runs" / "r1" / "reviews", request(**options))


def typing(monkeypatch, *lines):
    answers = iter(lines)

    def read(prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", read)


def test_closing_the_window_is_not_approval(tmp_path, monkeypatch, capsys):
    item = ticket(tmp_path)
    typing(monkeypatch)
    assert main(["--home", str(tmp_path), "review", "--id", "r1", "approve"]) == 1
    assert item.decision is None and len(pending(tmp_path)) == 1
    typing(monkeypatch, "a")
    assert main(["--home", str(tmp_path), "review"]) == 0
    assert item.decision.status == "done" and not pending(tmp_path)
    with pytest.raises(FileExistsError):
        item.decide("blocked")


def test_cli_chat_then_request_changes(tmp_path, monkeypatch, capsys):
    item = ticket(tmp_path, chat=["sh", "-c", "pwd > chatted"], chat_cwd=str(tmp_path), context="\x1b[2Jhidden")
    typing(monkeypatch, "c", "r", "", "r", "fix x", "and y", "")
    assert main(["--home", str(tmp_path), "review"]) == 0
    assert (tmp_path / "chatted").exists()
    assert (item.decision.status, item.decision.feedback) == ("revise", "fix x\nand y")
    assert "\x1b" not in capsys.readouterr().out


def test_interactive_request_starts_once_then_resumes(tmp_path, monkeypatch):
    log = tmp_path / "log"
    item = ticket(
        tmp_path,
        kind="interactive",
        workspace=str(tmp_path),
        start=["sh", "-c", f"echo start >> {log}"],
        chat=["sh", "-c", f"echo resume >> {log}"],
    )
    typing(monkeypatch)
    main(["--home", str(tmp_path), "review"])
    typing(monkeypatch, "c", "a")
    main(["--home", str(tmp_path), "review"])
    assert log.read_text().split() == ["start", "resume"] and item.decision.status == "done"


def test_exit_is_enough_once_outputs_are_written(tmp_path, monkeypatch):
    out = tmp_path / "goals.md"
    out.write_text("from an earlier run")
    os.utime(out, (1, 1))
    options = {"kind": "interactive", "workspace": str(tmp_path), "files": {"goals": str(out)}}

    def start(path, command):
        item = ticket(tmp_path, path=path, start=["sh", "-c", command], chat=["sh", "-c", command], **options)
        return item, main(["--home", str(tmp_path), "review", "--id", "r1", path])

    typing(monkeypatch)  # No menu answers: anything but an automatic accept stays pending.
    assert start("nothing-new", "true")[0].decision is None
    assert start("crashed", f"echo new > {out}; exit 1")[0].decision is None
    item, code = start("written", f"echo new > {out}")
    assert code == 0 and item.decision.status == "done"


def test_one_window_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(review_module, "POLL_SECONDS", 0.01)
    terminal = Silent()

    async def scenario():
        desk = Desk(tmp_path, tmp_path / "runs/r1/reviews", terminal, Progress(Flow(step("a")[0]), "r1", on=False))
        asks = [asyncio.create_task(desk.ask(request(path))) for path in ("a", "b")]
        await asyncio.sleep(0.1)
        assert terminal.opened == ["a"]
        next(t for t in pending(tmp_path) if t.request.path == "a").decide("done")
        await asyncio.sleep(0.1)
        assert terminal.opened == ["a", "b"]
        pending(tmp_path)[0].decide("done")
        await asyncio.gather(*asks)

    asyncio.run(scenario())


def test_failed_window_leaves_review_pending_and_decision_survives_restart(tmp_path, go, capsys):
    class Broken:
        def open(self, command, *, cwd, title):
            raise TerminalError("not allowed")

    worker, agent = step("w")
    flow = Flow(worker * Human("ok"))

    async def interrupted():
        async with asyncio.timeout(1):
            await flow.run(workspace=tmp_path, isolate=False, home=tmp_path / "home", run_id="r1", terminal=Broken())

    with pytest.raises(TimeoutError):
        asyncio.run(interrupted())
    assert "not allowed" in capsys.readouterr().err
    pending(tmp_path / "home")[0].decide("done")  # Answered while nothing is running.
    assert go(flow, workspace=tmp_path, terminal=Silent()).status == "done" and len(agent.turns) == 1


def test_interactive_step(go, tmp_path):
    class User:
        def open(self, command, *, cwd, title):
            item = pending(Path(command[-5]))[0]
            assert item.request.start[0] == "chat"
            (cwd / "out.md").write_text("made together")
            item.decide("done")

    talk = Step("talk", Scripted(None, chat=["chat"]), "Interview me", outputs={"o": "out.md"}, interactive=True)
    result = go(Flow(talk), terminal=User())
    assert result.status == "done" and result.artifacts["o"].load() == "made together"


def test_default_terminal_is_configurable():
    chosen = Silent()
    DefaultTerminal.use(chosen)
    try:
        DefaultTerminal.open(["x"], cwd=Path("/"), title="t")
        assert chosen.opened == ["x"]
    finally:
        DefaultTerminal.use(None)
    assert isinstance(DefaultTerminal.backend, Ghostty | NoTerminal)


def test_ghostty_passes_values_as_arguments(monkeypatch):
    calls = []

    def run(args, **options):
        calls.append((args, options))
        return subprocess.CompletedProcess(args, 0, stdout="window-1\n")

    monkeypatch.setattr(subprocess, "run", run)
    Ghostty().open(["echo", 'a "b" $c'], cwd=Path("/x y"), title='say "hi"')
    args, options = calls[0]
    assert args[:2] == ["osascript", "-"] and args[3:] == ["/x y", 'say "hi"']
    assert shlex.split(args[2])[-2:] == ["echo", 'a "b" $c']
    assert "say" not in options["input"]
    ghostty = Ghostty()
    for name in ("a", "b"):
        ghostty.open_tab([name], cwd=Path("/"), title=name)
    assert calls[-2][0][3:] == ["/", "a"] and calls[-1][0][3:] == ["/", "b", "window-1"]


def test_claude_command_and_reply(tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$@\" > args\ncat > prompt\n"
        'echo \'{"type":"result","total_cost_usd":0.25,"structured_output":{"status":"done","feedback":"","summary":"ok"}}\'\n'
    )
    os.chmod(fake, 0o755)
    claude = Claude(skills=["x"], hooks={"Stop": []}, allowed_tools=["Bash(pytest *)"], executable=str(fake))
    launcher = Launcher(Host(), Room("r", tmp_path, tmp_path / "home"), Leash(tmp_path / "lock"), agent=True)
    turn = Turn("s", "hello", tmp_path, "id-1", True, ("done", "blocked"), launcher, readable=(tmp_path / "a",))
    reply = asyncio.run(claude.run(turn))
    assert (reply.status, reply.summary, reply.cost_usd) == ("done", "ok", 0.25)
    args = (tmp_path / "args").read_text().splitlines()
    assert args[args.index("--resume") + 1] == "id-1" and (tmp_path / "prompt").read_text() == "hello"
    assert claude.start_command(turn)[-1] == "hello"
    for command in (args, claude.start_command(turn), claude.chat_command(turn)):
        assert f"--allowedTools=Bash(pytest *),Read(/{tmp_path}/a/**)" in command
        assert not any(arg.startswith("--add-dir") for arg in command)

    fake.write_text("#!/bin/sh\necho 'not logged in' >&2\nexit 1\n")
    with pytest.raises(RuntimeError, match="not logged in"):
        asyncio.run(claude.run(turn))
    fake.write_text(
        '#!/bin/sh\ncat > /dev/null\necho \'{"type":"result","is_error":true,"result":"limit","total_cost_usd":1}\'\n'
    )
    reply = asyncio.run(claude.run(turn))
    assert (reply.status, reply.cost_usd) == ("failed", 1)


def test_an_interactive_step_can_finish_a_task_directory(tmp_path):
    from mickro_factory.cli import _finished

    folder = tmp_path / "tasks"
    options = {"kind": "interactive", "workspace": str(tmp_path), "files": {"tasks": str(folder)}}
    ticket = Ticket.create(tmp_path / "reviews", Request(run_id="r", path="plan", cause="c", **options))
    assert not _finished(ticket)
    folder.mkdir()
    assert not _finished(ticket)
    (folder / "task-a.md").write_text("# A")
    assert _finished(ticket)
