import asyncio
import io

import pytest
from conftest import Person, step
from rich.console import Console

from mickro_factory import Check, Flow, Human, Reply, TaskFile, each
from mickro_factory.models import Outcome
from mickro_factory.progress import Progress, clock, headline
from mickro_factory.tasks import Task


def console(width=100, height=30, terminal=True):
    return Console(file=io.StringIO(), width=width, height=height, force_terminal=terminal, color_system=None)


def text(progress, **options):
    out = Console(file=io.StringIO(), width=progress.console.width, color_system=None)
    out.print(progress.render(**options))
    return out.file.getvalue()


def line(progress, name):
    return next(line for line in text(progress).splitlines() if f" {name} " in line)


def factory():
    plan, run = step("plan", outputs={"tasks": TaskFile("t.json")})[0], step("execute")[0]
    body = ((run * Check("tests", "true")).limit(3) * step("review")[0]).limit(4)
    tasks = each(body, over="tasks", concurrency=2)
    return Flow(plan * Human("ok") >> tasks >> Check("final", "true"), tasks - "incomplete" >> Human("escalate"))


def tasks(*items):
    return [Task(id=id, goal="g", acceptance=["a"], depends_on=needs) for id, *needs in items]


def started(**options):
    """A progress view with the fan-out of `factory()` running."""
    view = Progress(factory(), "r1", console=console(**options))
    unit = view.flow.units["tasks"]
    view.begin("tasks", unit)
    return view, unit


def test_fan_out_shows_stage_rounds_limits_and_dependencies():
    view, unit = started()
    view.schedule("tasks", tasks(["a"], ["b"], ["c", "a", "b"]), unit.body, 2)
    outer = f"tasks[a]/{unit.body.name}"
    inner = f"{outer}/{unit.body.worker.name}#1"
    view.task_started("tasks[a]")
    view.round(outer, 1, 4)
    view.round(inner, 1, 3)
    assert "round 1/3" in line(view, "a") and "execute › tests › review" in line(view, "a")
    view.round(inner, 2, 3)
    assert "round 2/3" in line(view, "a")
    view.end(inner, Outcome(status="done"))
    view.round(outer, 2, 4)
    view.round(f"{outer}/{unit.body.worker.name}#2", 1, 3)
    assert "round 2/4" in line(view, "a")  # The loop that repeats, not the fresh inner one.
    assert "needs a, b" in line(view, "c") and "0/3 done · 1/2 running · 2 waiting" in line(view, "tasks")
    view.end("tasks[a]", Outcome(status="done"))
    view.end("tasks[b]", Outcome(status="blocked", feedback="no key"))
    view.task_held("tasks[c]", ["b"])
    assert "1/3 done" in line(view, "tasks") and "2 stopped" in line(view, "tasks")
    assert "no key" in line(view, "b") and "blocked by b" in line(view, "c")
    assert "only if tasks is incomplete" in line(view, "escalate")


def test_long_lists_keep_what_matters_and_fit_the_terminal():
    view, unit = started(height=16)
    view.schedule("tasks", tasks(*([f"t{n}"] for n in range(30))), unit.body, 2)
    for n in range(12):
        view.task_started(f"tasks[t{n}]")
        view.end(f"tasks[t{n}]", Outcome(status="failed" if n == 3 else "done"))
    view.task_started("tasks[t20]")
    view.asking(f"tasks[t20]/{unit.body.name}/ok#1", "fac review --id r1 x")
    shown = text(view)
    assert len(shown.splitlines()) <= 16
    assert " t3 " in shown and " t20 " in shown and "waiting for you" in line(view, "t20")
    assert "done" in shown.split("…")[1] and "fac review --id r1 x" in shown
    assert len(text(view, final=True).splitlines()) > 30


@pytest.mark.parametrize("width", [30, 60, 200])
def test_any_width(width):
    view, unit = started(width=width)
    view.schedule("tasks", tasks(["a-very-long-task-name-that-does-not-fit-anywhere"]), unit.body, 1)
    view.task_started("tasks[a-very-long-task-name-that-does-not-fit-anywhere]")
    assert max(map(len, text(view).splitlines())) <= min(width, 100)


def test_agent_text_cannot_control_the_terminal():
    view, _ = started()
    view.live("tasks")
    view.end("tasks", Outcome(status="failed", feedback="\x1b[2J[bold]x\nsecond\x07"))
    for shown in (text(view), view.console.file.getvalue()):
        assert "\x1b[2J" not in shown and "\x07" not in shown and "[bold]x second" in shown


def test_headline_and_clock():
    assert headline("`pytest -q` exited with 1:\n....\n1 failed, 2 passed\n") == "1 failed, 2 passed"
    assert headline("Fix the title\nand the date") == "Fix the title and the date"
    assert (clock(65), clock(3725)) == ("1:05", "1:02:05")


def test_run_logs_without_a_terminal_and_replays_quietly(go, capsys):
    worker, _ = step("worker", Reply("done", cost_usd=0.5))
    person = Person(lambda r: ("revise", "shorter") if len(person.seen) == 1 else ("done", ""))
    last = Check("last", "test -e ok")
    flow = Flow(worker * Human("ok") >> last)
    assert go(flow, terminal=person, budget_usd=9).status == "revise"
    log = capsys.readouterr().err
    assert "worker  ok asked for changes: shorter" in log and "approved in round 2" in log and "$1.00" in log
    assert "✗ last" in log and 'again with id "r1"' in log and "\x1b" not in log
    go(flow, terminal=person)
    assert "approved" not in capsys.readouterr().err  # Finished earlier, so not news.


def test_progress_off_still_says_when_a_person_is_needed(go, capsys):
    person = Person(lambda r: ("done", ""))
    go(Flow(step("w")[0] * Human("ok")), terminal=person, progress=False)
    log = capsys.readouterr().err
    assert log.startswith("Waiting for you: fac --home") and len(log.splitlines()) == 1


def test_live_view_is_restored_when_interrupted():
    async def scenario():
        view = Progress(factory(), "r1", console=console())
        with pytest.raises(asyncio.CancelledError):
            async with view:
                view.begin("tasks", view.flow.units["tasks"])
                await asyncio.sleep(0.05)
                raise asyncio.CancelledError
        return view.console.file.getvalue()

    shown = asyncio.run(scenario())
    assert "interrupted" in shown and shown.count("\x1b[?25l") == shown.count("\x1b[?25h")
