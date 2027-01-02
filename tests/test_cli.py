import json
import os
import stat
import subprocess
import sys

import pytest
from conftest import Person, step

from mickro_factory import Check, Flow, FlowError, Human, each
from mickro_factory import watch as watching
from mickro_factory.activity import LIMIT, ActivityLog, ActivityReader
from mickro_factory.cli import main
from mickro_factory.harness import _report_event
from mickro_factory.recipe import load_flow
from mickro_factory.review import Request, Ticket
from mickro_factory.status import load, load_all

RECIPE = """
from mickro_factory import Check, Flow, Reply, Scripted, Step
def work(turn):
    turn.report("tool", "Bash  ls")
    turn.report("text", "\\x1b[2Jlooking [bold]around")
    return Reply("done", summary=turn.inputs["idea"])
part = Flow(Step("work", Scripted(work), "Do it", ["idea"]), name="part")
factory = Flow(part >> Check("gate", "echo checking; test -e open"), name="demo")
"""


@pytest.fixture
def fac(tmp_path, monkeypatch, capsys):
    """Run `fac` and return (exit code, stdout, stderr)."""
    (tmp_path / "recipe.py").write_text(RECIPE)
    monkeypatch.setenv("COLUMNS", "120")

    def run(*args):
        code = main(["--home", str(tmp_path / "home"), *args])
        return code, *capsys.readouterr()

    return run


def test_run_continue_list_and_watch(fac, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    recipe = str(tmp_path / "recipe.py")
    code, out, _ = fac("run", recipe, "--id", "shop", "--workspace", str(work), "--in-place", "--input", "idea=a=b")
    assert code == 1 and out.startswith("revise")
    _, out, _ = fac("list", "agents")
    assert "shop" in out and "part" in out and "stopped" in out
    (work / "open").touch()
    # The workspace, inputs and isolation are remembered.
    code, out, err = fac("run", recipe, "--id", "shop")
    assert code == 0 and "✓ gate" in err and "✓ part" not in err
    code, out, err = fac("run", recipe, "--id", "two", "--workspace", str(work), "--in-place", "--input", "idea=x")
    assert code == 0 and "✓ gate" in err
    assert "already finished" in fac("run", recipe, "--id", "two")[2]
    _, out, _ = fac("list", "runs")
    assert out.index("two") < out.index("shop") and "done" in out
    _, out, _ = fac("watch", "part")
    assert "▸ Bash  ls" in out and "looking [bold]around" in out and "\x1b" not in out and "part: done" in out
    _, out, _ = fac("watch", "--id", "two", "gate")
    assert "checking" in out and "Bash  ls" not in out


def test_clean_previews_then_removes_only_successful_runs(fac, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "open").touch()
    recipe = str(tmp_path / "recipe.py")
    code, _, err = fac(
        "run", recipe, "--id", "done", "--workspace", str(work), "--in-place", "--input", "idea=x"
    )
    assert code == 0, err
    (work / "open").unlink()
    code, _, _ = fac(
        "run", recipe, "--id", "unfinished", "--workspace", str(work), "--in-place", "--input", "idea=x"
    )
    assert code == 1
    finished = tmp_path / "home/runs/done"
    unfinished = tmp_path / "home/runs/unfinished"

    code, out, _ = fac("clean")
    assert code == 0 and "done" in out and "unfinished" not in out and "Preview only" in out
    assert finished.exists() and unfinished.exists()

    code, out, _ = fac("clean", "--yes")
    assert code == 0 and "Cleaned done" in out
    assert not finished.exists() and unfinished.exists()


def test_clean_skips_runs_with_pending_reviews(fac, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "open").touch()
    code, _, err = fac(
        "run",
        str(tmp_path / "recipe.py"),
        "--id",
        "review",
        "--workspace",
        str(work),
        "--in-place",
        "--input",
        "idea=x",
    )
    assert code == 0, err
    Ticket.create(
        tmp_path / "home" / "runs" / "review" / "reviews",
        Request(run_id="review", path="review", cause="start", kind="review", workspace=str(work)),
    )

    code, out, _ = fac("clean", "--yes")
    assert code == 0 and "Skipped pending reviews: review" in out
    assert (tmp_path / "home/runs/review").exists()


def test_clean_removes_isolated_worktrees_and_scoped_branches(fac, repo, tmp_path):
    (repo / "open").touch()
    subprocess.run(["git", "add", "open"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "open gate"], cwd=repo, check=True)
    code, _, err = fac(
        "run", str(tmp_path / "recipe.py"), "--id", "isolated", "--workspace", str(repo), "--input", "idea=x"
    )
    assert code == 0, err

    branches = subprocess.check_output(
        ["git", "branch", "--list", "factory/isolated/*"], cwd=repo, text=True
    ).splitlines()
    worktrees = subprocess.check_output(["git", "worktree", "list", "--porcelain"], cwd=repo, text=True)
    assert branches and str(tmp_path / "home/runs/isolated/worktrees/main") in worktrees

    code, _, err = fac("clean", "--id", "isolated", "--yes")
    assert code == 0 and not err
    assert not subprocess.check_output(["git", "branch", "--list", "factory/isolated/*"], cwd=repo, text=True)
    assert str(tmp_path / "home/runs/isolated/worktrees/main") not in subprocess.check_output(
        ["git", "worktree", "list", "--porcelain"], cwd=repo, text=True
    )


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["list", "agents"], "No runs yet"),
        (["watch", "--id", "nope", "x"], "No run with id 'nope'"),
        (["list", "agents", "--id", "../x"], "Invalid name"),
        (["run", "missing.py"], "No such file"),
        (["run", "RECIPE", "--input", "idea"], "NAME=VALUE"),
        (["run", "RECIPE", "--in-place"], "'work' needs idea"),
    ],
)
def test_mistakes_are_one_line(fac, tmp_path, args, message):
    code, _, err = fac(*[str(tmp_path / "recipe.py") if arg == "RECIPE" else arg for arg in args])
    assert code == 2 and message in err and len(err.splitlines()) == 1


def test_recipe_selection(tmp_path):
    file = tmp_path / "recipe.py"
    file.write_text(RECIPE)
    assert load_flow(str(file)).name == "demo"  # Not the flow nested inside it.
    assert load_flow(f"{file}:part").name == "part"
    with pytest.raises(FlowError, match="no flow named 'x'"):
        load_flow(f"{file}:x")
    file.write_text(RECIPE + "\nother = Flow(Check('c', 'true'))\n")
    with pytest.raises(FlowError, match=r"recipe.py:factory, recipe.py:other"):
        load_flow(str(file))


def test_task_figures_survive_a_resume(go, tmp_path):
    body, _ = step("body")
    last, _ = step("last", lambda turn: 1 / 0, "done")
    flow = Flow(each(body * Check("c", "true"), over="tasks", isolation="shared") >> last)
    tasks = [{"id": id, "goal": "g", "acceptance": ["a"]} for id in ("a", "b")]
    assert go(flow, {"tasks": tasks}).status == "failed"
    directory = tmp_path / "home/runs/r1"
    before = load(directory)
    assert before.state == "failed" and [row.name for _, row in before.walk()] == ["tasks", "a", "b", "last"]
    assert go(flow).status == "done"
    after = load(directory)
    assert after.agents[0] == before.agents[0] and after.started == before.started
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_interrupted_and_waiting_runs_are_recognised(go, tmp_path):
    states = []

    def answer(request):
        states.append(load_all(tmp_path / "home")[0].state)
        return "done", ""

    go(Flow(step("w")[0] * Human("ok")), terminal=Person(answer))
    assert states == ["waiting for you"]
    status = load(tmp_path / "home/runs/r1")
    crashed = status.model_copy(update={"result": None, "active": True, "pid": 2**30})
    assert crashed.state == "interrupted"
    assert crashed.model_copy(update={"pid": os.getpid()}).state == "running"


def test_runs_without_a_status_file_are_still_listed(tmp_path):
    directory = tmp_path / "runs/old"
    directory.mkdir(parents=True)
    events = [{"kind": "run_start", "flow": "f"}, {"kind": "cost", "usd": 0.5}, {"kind": "run_end", "status": "done"}]
    (directory / "journal.jsonl").write_text("\n".join(map(json.dumps, events)))
    (run,) = load_all(tmp_path)
    assert (run.run_id, run.flow, run.state, run.spent) == ("old", "f", "done", 0.5)


def test_activity_reader_waits_for_complete_lines(tmp_path):
    file = tmp_path / "a"
    log, reader = ActivityLog(file), ActivityReader(file)
    log.add("a", "s", "p", "text", "x" * (LIMIT + 7))
    assert "7 more characters" in next(reader.new()).text
    with file.open("a") as raw:
        raw.write('{"half')
    assert list(reader.new()) == []
    with file.open("a") as raw:
        raw.write('"\n')
    log.add("a", "s", "p", "text", "next")
    assert [entry.text for entry in reader.new()] == ["next"]


def test_watch_all_opens_each_running_agent_once(go, tmp_path, monkeypatch):
    from rich.console import Console

    opened = []

    class Tabs:
        def open_tab(self, command, *, cwd, title):
            opened.append(command)

        open = open_tab

    from mickro_factory import DefaultTerminal

    directory = tmp_path / "home/runs/r1"
    looks = []

    def look(_):
        looks.append(1)
        if len(looks) > 2:  # Seen twice while running, then the run ends.
            raise KeyboardInterrupt

    def during(turn):
        monkeypatch.setattr(watching.time, "sleep", look)
        with pytest.raises(KeyboardInterrupt):
            watching.follow_all(directory, lambda name: ["watch", name], Console(quiet=True))
        return "done"

    DefaultTerminal.use(Tabs())
    try:
        go(Flow(step("w", during)[0]))
    finally:
        DefaultTerminal.use(None)
    assert opened == [["watch", "w"]]


def test_claude_events_become_activity():
    seen = []
    for event in (
        {"type": "assistant", "message": {"content": [{"type": "thinking"}, {"type": "text", "text": "Hi "}]}},
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]},
        },
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": [{"type": "text", "text": "a"}]}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "StructuredOutput", "input": {}}]}},
        {"type": "user", "message": {"content": "plain"}},
        {"type": "user"},
    ):
        _report_event(event, lambda kind, text: seen.append((kind, text)))
    assert seen == [("text", "Hi"), ("tool", "Bash  ls"), ("result", "a")]


def test_top_says_how_to_install_textual(fac, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    (work / "open").touch()
    fac("run", str(tmp_path / "recipe.py"), "--workspace", str(work), "--in-place", "--input", "idea=x")
    monkeypatch.delitem(sys.modules, "mickro_factory.top", raising=False)
    for name in ["textual", *(name for name in sys.modules if name.startswith("textual."))]:
        monkeypatch.setitem(sys.modules, name, None)  # as if it were not installed
    code, _, err = fac("top")
    assert code == 1 and "pip install 'mickro-factory[tui]'" in err
    assert "No run with id 'nope'" in fac("top", "--id", "nope")[2]


CHATTY = """
import sys
from mickro_factory import Flow, Reply, Scripted, Step
note = "import pathlib, sys; pathlib.Path('opened').write_text(sys.argv[1])"
def harness(status):
    return Scripted(lambda turn: Reply(status), chat=[sys.executable, "-c", note])
factory = Flow(Step("code", harness("done"), "x") * Step("review", harness("done"), "x") >> Step("last", harness("blocked"), "x"))
"""


def test_chat_opens_a_conversation_unless_its_agent_is_working(fac, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "recipe.py").write_text(CHATTY)
    fac("run", str(tmp_path / "recipe.py"), "--id", "shop", "--workspace", str(work), "--in-place")
    directory = tmp_path / "home/runs/shop"
    row = load(directory).agents[0]
    ids = {conversation.stage: conversation.id for conversation in row.sessions}
    assert list(ids) == ["code", "review"]
    for asked, stage in ((f"{row.name}/code", "code"), (row.name, "review")):
        assert fac("chat", "--id", "shop", asked)[0] == 0
        assert (work / "opened").read_text() == ids[stage]
    assert "It has: code, review" in fac("chat", f"{row.name}/nope")[2]
    assert "No agent named 'nope'" in fac("chat", "nope")[2]
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o700 for path in (directory, directory / "chats"))

    status = load(directory)
    status.active, status.pid, status.agents[0].state = True, os.getpid(), "running"
    status.save(directory)
    code, _, err = fac("chat", row.name)
    assert code == 2 and "still working" in err
