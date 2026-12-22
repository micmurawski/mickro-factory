import asyncio
import io
import json
import os
import sys
from contextlib import nullcontext

import pytest
from conftest import step
from rich.console import Console

pytest.importorskip("textual")

from mickro_factory import Check, Flow, Human, TaskFile, each
from mickro_factory.activity import ActivityLog, ActivityReader
from mickro_factory.models import Outcome
from mickro_factory.progress import Progress
from mickro_factory.status import Chat
from mickro_factory.tasks import Task
from mickro_factory.top import Session, Top, attempts


def factory():
    plan, run = step("plan", outputs={"tasks": TaskFile("t.json")})[0], step("execute")[0]
    body = (run * Check("tests", "true")).limit(3) * Human("ok")
    return Flow(plan >> each(body, over="tasks", concurrency=2))


def running(directory):
    """A run in the middle of its tasks: one failed, one waiting for a person, two waiting for that one."""
    view = Progress(factory(), "r1", console=Console(file=io.StringIO()), directory=directory, budget_usd=3)
    unit = view.flow.units["tasks"]
    items = [("d", ["b", "c"]), ("a", []), ("b", []), ("c", ["b"])]
    tasks = [Task(id=id, goal=f"Build {id}.\nCarefully.", acceptance=[f"{id} works"], depends_on=n) for id, n in items]
    log = ActivityLog(directory / "activity.jsonl")
    view.begin("plan", view.flow.units["plan"])
    view.end("plan", Outcome(status="done"))
    view.begin("tasks", unit)
    view.schedule("tasks", tasks, unit.body, 2)
    for name in ("a", "b"):
        view.task_started(f"tasks[{name}]")
        log.add(name, "execute", f"tasks[{name}]/execute#1", "start", "")
        log.add(name, "execute", f"tasks[{name}]/execute#1", "tool", "Read src/thing.py")
        log.add(name, "execute", f"tasks[{name}]/execute#1", "end", "done\nAll good")
    view.end("tasks[a]", Outcome(status="failed", feedback="tests broke"))
    log.add("b", "ok", "tasks[b]/ok", "start", "")
    view.asking(f"tasks[b]/{unit.body.name}/ok", "fac review --id r1 b")
    log.close()
    return view


def plain(renderable):
    console = Console(file=io.StringIO(), width=100, color_system=None)
    console.print(renderable)
    return console.file.getvalue()


def snapshot(directory):
    return {path: path.stat().st_mtime_ns for path in directory.rglob("*")}


def test_attempts_come_from_start_and_end_entries(tmp_path):
    running(tmp_path)
    found = attempts(ActivityReader(tmp_path / "activity.jsonl").new())
    assert [(a.stage, a.round, a.result) for a in found["a"]] == [("execute", 1, "done")]
    assert [(a.stage, a.result, a.end) for a in found["b"]][-1] == ("ok", "running", None)


def test_top_lists_tasks_after_what_they_need_and_finds_what_needs_you(tmp_path):
    running(tmp_path)
    before = snapshot(tmp_path)
    app = Top(tmp_path, tmp_path.parent)
    handed: list[list[str]] = []
    app.hand_over = handed.append

    async def scenario():
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            table = app.query_one("DataTable")
            keys = [str(key.value) for key in table.rows]
            assert keys == ["plan", "tasks", "tasks/a", "tasks/b", "tasks/c", "tasks/d"]
            assert "◆1" in str(app.header()) and "of $3.00" in str(app.header())
            hints = {line.key: str(app.hint(line)) for line in app.lines()}
            assert hints["tasks/b"] == "waiting for you · blocks 2  [r]"
            assert hints["tasks/d"] == "needs b, c" and hints["tasks/a"] == "tests broke"
            await pilot.press("n")
            assert app.selected == "tasks/a"
            await pilot.press("n")
            assert app.selected == "tasks/b"
            details = plain(app.details(app.current()))
            assert "Build b." in details and "b works" in details and "needed by: d, c" in details
            assert "fac review --id r1 b" in details
            assert "Read src/thing.py" in str(app.query_one("#activity").render())
            await pilot.press("r", "w")
            await pilot.press("k", "r")  # a has stopped, so there is nothing to answer
            await pilot.press("f", "f")  # attention
            assert [str(key.value) for key in table.rows] == ["plan", "tasks", "tasks/a", "tasks/b"]
            await pilot.press("f")  # done
            assert [str(key.value) for key in table.rows] == ["plan", "tasks"]
            await pilot.press("q")

    asyncio.run(scenario())
    tail = ["--home", str(tmp_path.parent)]
    assert handed == [
        [sys.executable, "-m", "mickro_factory", *tail, "review", "--id", "r1", "b"],
        [sys.executable, "-m", "mickro_factory", *tail, "watch", "--id", "r1", "b"],
    ]
    assert snapshot(tmp_path) == before  # Looking changes nothing.


def test_top_shows_a_finished_run_with_its_clock_stopped(go, tmp_path):
    body, _ = step("body")
    flow = Flow(each(body * Check("c", "true"), over="tasks", isolation="shared"))
    tasks = [{"id": "a", "goal": "g", "acceptance": ["x"]}]
    tasks.append({"id": "b", "goal": "g", "acceptance": ["x"], "depends_on": ["a"]})
    assert go(flow, {"tasks": tasks}).status == "done"
    app = Top(tmp_path / "home/runs/r1", tmp_path / "home")

    async def scenario():
        async with app.run_test(size=(120, 24)) as pilot:
            await pilot.pause()
            assert [str(key.value) for key in app.query_one("DataTable").rows] == ["tasks", "tasks/a", "tasks/b"]
            assert app.now == app.status.updated and " done " in str(app.header())
            await pilot.press("j")
            assert app.selected == "tasks/a"
            details = plain(app.details(app.current()))
            assert "body" in details and "done" in details and "needed by: b" in details

    asyncio.run(scenario())


def test_top_returns_after_ctrl_c_in_handed_over_command(tmp_path, monkeypatch):
    running(tmp_path)
    app = Top(tmp_path, tmp_path.parent)
    seen_inputs: list[str] = []
    monkeypatch.setattr("builtins.input", lambda prompt="": seen_inputs.append(prompt) or "")
    monkeypatch.setattr(app, "suspend", nullcontext)

    # Simulate Ctrl-C hitting both parent (asyncio.run SIGINT handler) and child.
    interrupted = [
        sys.executable,
        "-c",
        (
            "import os, signal; "
            "assert signal.getsignal(signal.SIGINT) is signal.default_int_handler; "
            f"os.kill({os.getpid()}, signal.SIGINT); "
            "raise SystemExit(130)"
        ),
    ]
    normal = [sys.executable, "-c", "pass"]

    async def scenario():
        async with app.run_test(size=(120, 24)) as pilot:
            await pilot.pause()
            app.hand_over(interrupted)
            await pilot.pause()  # Fails with CancelledError/KeyboardInterrupt if SIGINT cancelled main_task.
            assert seen_inputs == []
            app.hand_over(normal)
            await pilot.pause()
            assert len(seen_inputs) == 1
            await pilot.press("q")

    asyncio.run(scenario())


def test_top_shows_progress_and_copies_from_a_session(tmp_path, monkeypatch):
    view = running(tmp_path)
    view.reported("tasks[a]/execute#1", "PROGRESS [x] 1: test_a passes\nPROGRESS: tidying up")
    view.session("tasks[a]/execute#1", "5e55-10", Chat(cwd=str(tmp_path), command=["true"]))
    view.session("tasks[b]/execute#1", "5e55-11", Chat(cwd=str(tmp_path), command=["true"]))
    log = ActivityLog(tmp_path / "activity.jsonl")
    log.add("a", "execute", "tasks[a]/execute#2", "result", "first line\nsecond line\nthird line")
    copied, handed = [], []
    monkeypatch.setattr("mickro_factory.top.to_clipboard", copied.append)
    app = Top(tmp_path, tmp_path.parent)
    app.hand_over = handed.append

    async def scenario():
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("j", "j")
            details = plain(app.details(app.current()))
            assert "☑ a works" in details and "tidying up" in details and "session execute: 5e55-10" in details

            await pilot.press("y")  # nothing is selected: the whole session
            assert "Build a." in copied[0] and "second line\nthird line" in copied[0] and "All good" in copied[0]

            await pilot.press("o", "escape", "enter", "f", "n")  # the last two belong to the list
            await pilot.pause()
            assert isinstance(app.screen, Session) and app.wanted == "all" and app.selected == "tasks/a"
            result = next(w for w in app.screen.query("#session Static") if "second line" in str(w.render()))
            await pilot.mouse_down(result, offset=(0, 1))
            await pilot.hover(result, offset=(10, 2))
            await pilot.mouse_up(result, offset=(10, 2))
            log.add("a", "execute", "tasks[a]/execute#2", "text", "more to say")
            app.poll()  # The selection survives what the agent does meanwhile.
            await pilot.pause()
            assert any("more to say" in str(w.render()) for w in app.screen.query("#session Static"))
            await pilot.press("y")
            assert copied[1].startswith("second line\nthird") and "first" not in copied[1]
            await pilot.press("ctrl+c")
            assert copied[2] == copied[1]
            await pilot.press("c", "escape")
            assert not isinstance(app.screen, Session)
            await pilot.press("j", "c")  # b still runs, so nobody else may write in its conversation

            await pilot.mouse_down("#details", offset=(0, 1))
            await pilot.hover("#details", offset=(6, 1))
            await pilot.mouse_up("#details", offset=(6, 1))
            app.poll()
            await pilot.press("y")
            assert copied[3].startswith("Build")

    asyncio.run(scenario())
    log.close()
    assert [command[-1] for command in handed] == ["a/execute"] and "chat" in handed[0]


def test_top_retries_a_task_and_resumes_the_run(go, tmp_path):
    from conftest import Person

    from mickro_factory.terminal import DefaultTerminal, NoTerminal

    body, _ = step("body")
    flow = Flow(each(body, over="tasks", isolation="shared") >> Human("ok"))
    tasks = [
        {"id": "a", "goal": "g", "acceptance": ["x"]},
        {"id": "b", "goal": "g", "acceptance": ["x"], "depends_on": ["a"]},
    ]
    assert go(flow, {"tasks": tasks}, terminal=Person(lambda request: ("blocked", "later"))).status == "blocked"
    directory = tmp_path / "home/runs/r1"
    (directory / "launch.json").write_text(json.dumps({"cwd": str(tmp_path)}))
    opened, handed = [], []

    class Window:
        def open(self, command, *, cwd, title):
            opened.append((command, cwd, title))

    app = Top(directory, tmp_path / "home")
    app.hand_over = handed.append

    async def scenario():
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            await pilot.press("T")  # the each itself is no task
            await pilot.press("j", "T")
            assert app._retrying == "tasks[a]"
            await pilot.press("T")
            await pilot.pause()
            DefaultTerminal.use(Window())
            try:
                await pilot.press("R")
                DefaultTerminal.use(NoTerminal())
                await pilot.press("R")
            finally:
                DefaultTerminal.use(None)

    asyncio.run(scenario())
    events = [json.loads(line) for line in (directory / "journal.jsonl").read_text().splitlines()]
    assert [(e["path"], e["task"]) for e in events if e["kind"] == "retry"] == [("tasks", "a")]
    resume = [sys.executable, "-m", "mickro_factory", "--home", str(tmp_path / "home"), "resume", "--id", "r1"]
    assert opened == [(resume, tmp_path, "fac resume r1")] and handed == [resume]
