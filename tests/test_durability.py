"""Stopping at the worst moment, and continuing from there."""

import asyncio
import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import step

from mickro_factory import Check, Claude, Flow, Merge, Step, each, git
from mickro_factory import steps as steps_module
from mickro_factory.cli import main
from mickro_factory.models import TransientError, UsageLimitReached
from mickro_factory.process import run_to_end
from mickro_factory.steps import INTERRUPTED

LIMITED = """{"type":"rate_limit_event","rate_limit_info":{"status":"rejected","resetsAt":1797550200}}
{"type":"result","is_error":true,"result":"Try later"}"""
TASKS = [
    {"id": id, "goal": "g", "acceptance": ["a"], "depends_on": needs}
    for id, needs in (("a", []), ("b", []), ("c", ["a", "b"]))
]

RECIPE = """
from mickro_factory import *
work = Step("work", Claude(executable={agent!r}), "Work", inputs=["task"])
plan = Step("plan", Scripted(lambda t: (t.cwd / "t.json").write_text({tasks!r}) and Reply("done")), "Plan",
            outputs={{"tasks": TaskFile("t.json")}})
flow = Flow(plan >> each(work * Merge(), over="tasks", concurrency=2))
"""
# Writes a line every 0.1 s until the file `go` exists, as a busy agent would.
AGENT = """#!/bin/sh
cat > /dev/null
echo "$@" | grep -oE -- '--(resume|session-id) [a-z0-9-]+' >> {root}/sessions
until [ -e {root}/go ]; do echo $$ >> {root}/beats; sleep 0.1; done
echo $$ >> work-$$.txt
echo '{{"type":"result","structured_output":{{"status":"done","feedback":"","summary":""}}}}'
"""


def wait_for(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def lines(path):
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("stop", [signal.SIGKILL, signal.SIGHUP, signal.SIGTERM, "fac stop"])
def test_killed_during_parallel_tasks(tmp_path, repo, stop, capsys, monkeypatch):
    agent = tmp_path / "agent.sh"
    agent.write_text(AGENT.format(root=tmp_path))
    agent.chmod(0o755)
    recipe = tmp_path / "recipe.py"
    recipe.write_text(RECIPE.format(agent=str(agent), tasks=json.dumps(TASKS)))
    command = [sys.executable, "-m", "mickro_factory", "--home", str(tmp_path / "home")]
    process = subprocess.Popen([*command, "run", str(recipe), "--id", "x"], cwd=repo, start_new_session=True)
    beats = tmp_path / "beats"
    wait_for(lambda: len(set(lines(beats))) == 2)
    home = ["--home", str(tmp_path / "home")]
    if stop == "fac stop":
        assert main([*home, "stop"]) == 0 and "fac resume --id x" in capsys.readouterr().err
    else:
        process.send_signal(stop)
    process.wait(20)
    time.sleep(0.5)  # The guards notice and kill their agents.
    count = len(lines(beats))
    time.sleep(0.4)
    assert len(lines(beats)) == count, "an agent outlived the factory"

    (tmp_path / "go").touch()
    monkeypatch.chdir(tmp_path)  # The run remembers where it was started.
    assert main(["--home", str(tmp_path / "home"), "resume"]) == 0
    sessions = [line.split() for line in lines(tmp_path / "sessions")]
    first = {id for flag, id in sessions[:2]}
    assert {flag for flag, _ in sessions[:2]} == {"--session-id"}
    assert {id for flag, id in sessions if flag == "--resume"} == first, "the conversations were not continued"
    assert len(sessions) == 5  # a and b twice, c once.
    files = subprocess.check_output(["git", "ls-tree", "--name-only", "factory/x/main"], cwd=repo, text=True).split()
    assert len([name for name in files if name.startswith("work-")]) == 3
    assert main([*home, "stop"]) == 2 and "No run is running" in capsys.readouterr().err
    assert main([*home, "stop", "--id", "x"]) == 2 and "'x' is not running" in capsys.readouterr().err


def test_interrupted_step_gets_its_instructions_again(go):
    def killed(turn):
        raise KeyboardInterrupt

    work, agent = step("work", killed, "done")
    with pytest.raises(KeyboardInterrupt):
        go(Flow(work))
    assert go(Flow(work)).status == "done"
    first, second = agent.turns
    assert second.resume and second.session_id == first.session_id
    assert second.prompt.startswith(INTERRUPTED) and "Do work" in second.prompt


def test_temporary_problems_are_retried_in_the_same_conversation(go, monkeypatch, capsys):
    monkeypatch.setattr(steps_module, "RETRY_DELAYS", (0.01, 0.01))

    def offline(turn):
        raise TransientError("Connection error")

    work, agent = step("work", offline, offline, "done")
    assert go(Flow(work)).status == "done"
    assert [turn.resume for turn in agent.turns] == [False, True, True]
    assert len({turn.session_id for turn in agent.turns}) == 1
    assert "Connection error; trying again" in capsys.readouterr().err
    work, agent = step("work", offline)
    assert go(Flow(work), run_id="r2").status == "failed" and len(agent.turns) == 3


def test_usage_limit_pauses_all_tasks_without_failing_them(go):
    def limited(turn):
        raise UsageLimitReached("resets at 18:00")

    work, agent = step("work", "done", limited, "done", inputs=["task"])
    flow = Flow(each(work, over="tasks", isolation="shared"))
    result = go(flow, {"tasks": TASKS})
    assert (result.status, result.feedback) == ("usage limit", "resets at 18:00") and len(agent.turns) == 2
    assert go(flow).status == "done"
    assert [turn.inputs["task"]["id"] for turn in agent.turns] == ["a", "b", "b", "c"]
    assert agent.turns[2].session_id == agent.turns[1].session_id


@pytest.mark.parametrize(
    ("output", "code", "error"),
    [
        (LIMITED, 1, "UsageLimitReached: Claude: Try later It resets at"),
        ('{"type":"result","is_error":true,"result":"API Error","api_error_status":529}', 1, "TransientError"),
        ('{"type":"result","is_error":true,"result":"Connection error."}', 1, "TransientError"),
        ("", 137, "TransientError"),
        ('{"type":"result","is_error":true,"result":"Not logged in"}', 1, None),
    ],
)  # fmt: skip
def test_claude_problems_are_told_apart(output, code, error):
    from mickro_factory.process import Completed

    events = [json.loads(line) for line in output.splitlines()]
    limits = next((e["rate_limit_info"] for e in events if "rate_limit_info" in e), {})
    data = next((e for e in events if e["type"] == "result"), {})
    try:
        Claude._raise_if_temporary(Completed(code, output, ""), data, limits)
        found = None
    except (TransientError, UsageLimitReached) as exc:
        found = f"{type(exc).__name__}: {exc}"
    assert found is None if error is None else found.startswith(error)


def test_conversation_that_was_never_saved_is_started(go, tmp_path):
    agent = tmp_path / "agent.sh"
    agent.write_text(
        f'#!/bin/sh\ncat > /dev/null\ncase "$*" in *--resume*) echo "No conversation found with session ID: x" >&2; exit 1;; esac\n'
        f"[ -e {tmp_path}/once ] || {{ touch {tmp_path}/once; echo 'API Error: overloaded' >&2; exit 1; }}\n"
        'echo \'{"type":"result","structured_output":{"status":"done","feedback":"","summary":"ok"}}\'\n'
    )
    agent.chmod(0o755)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(steps_module, "RETRY_DELAYS", (0.01,))
        assert go(Flow(Step("work", Claude(executable=str(agent)), "Work"))).status == "done"


def run_git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


def test_crash_while_creating_a_worktree_or_merging(go, repo, monkeypatch):
    """Leaves what a kill leaves: a partial checkout, a stale lock and a half-applied merge."""
    seen = []

    def work(turn):
        id = turn.inputs["task"]["id"]
        seen.append((id, (turn.cwd / "base.txt").exists()))
        (turn.cwd / f"{id}.txt").write_text(id)
        return "done"

    body, _ = step("body", work, inputs=["task"])
    flow = Flow(each(body * Merge(), over="tasks"))
    real = git.fast_forward

    async def killed(target, commit):
        (target / "a.txt").write_text("hal")  # Half of the file was written.
        (Path(run_git(target, "rev-parse", "--absolute-git-dir").strip()) / "index.lock").touch()
        raise KeyboardInterrupt

    monkeypatch.setattr(git, "fast_forward", killed)
    with pytest.raises(KeyboardInterrupt):
        go(flow, {"tasks": TASKS}, workspace=repo, isolate=True)
    monkeypatch.setattr(git, "fast_forward", real)
    # The worktree of b exists, but its checkout never finished.
    from mickro_factory.models import slug

    partial = next(
        Path(p) for p in (repo.parent / "home/runs/r1/worktrees").iterdir() if p.name == "main"
    ).parent / slug("tasks[b]")
    run_git(repo, "worktree", "add", "-q", "--no-checkout", "-b", f"factory/r1/{slug('tasks[b]')}", str(partial))
    result = go(flow, workspace=repo, isolate=True)
    assert result.status == "done", result.feedback
    assert seen == [("a", True), ("b", True), ("c", True)]
    assert [run_git(repo, "show", f"{result.branch}:{id}.txt") for id in "abc"] == ["a", "b", "c"]
    assert "interrupted merge" in run_git(repo, "stash", "list")


def test_stale_branch_lock_is_removed(go, repo):
    """What a power cut leaves behind while a branch is being created."""
    body, _ = step("body", lambda turn: 1 / 0, "done", inputs=["task"])
    flow = Flow(each(body, over="tasks"))
    tasks = {"tasks": TASKS[:2]}
    assert go(flow, tasks, workspace=repo, isolate=True).status == "incomplete"
    branches = repo / ".git/refs/heads/factory/r1"
    (branches / "main.lock").touch()
    unrelated = repo / ".git/refs/heads/other.lock"
    unrelated.touch()
    assert go(flow, workspace=repo, isolate=True).status == "done"
    assert not (branches / "main.lock").exists() and unrelated.exists()


def test_git_finishes_when_the_run_is_cancelled(tmp_path):
    async def scenario():
        task = asyncio.create_task(
            run_to_end(["sh", "-c", "sleep 0.3; touch done"], cwd=tmp_path, lock=tmp_path / "lock")
        )
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (tmp_path / "done").exists()

    asyncio.run(scenario())


def test_resume_needs_something_to_resume(tmp_path, go, capsys):
    home = ["--home", str(tmp_path / "home")]
    assert main([*home, "resume"]) == 2 and "No unfinished runs" in capsys.readouterr().err
    go(Flow(Check("c", "false")))
    assert main([*home, "resume"]) == 2 and "started from Python" in capsys.readouterr().err


def test_commands_leave_nothing_running(go, tmp_path):
    go(Flow(Check("c", f"(while true; do echo x >> {tmp_path}/beats; sleep 0.05; done) & sleep 0.2")))
    count = len(lines(tmp_path / "beats"))
    time.sleep(0.3)
    assert count and len(lines(tmp_path / "beats")) == count


def test_commands_in_their_own_process_group_are_killed_too(tmp_path, repo):
    """Claude runs shell commands this way. One is still a child, the other lost its parent."""
    beat = tmp_path / "beat.py"
    beat.write_text(
        "import os, sys, time\nos.setsid()\nwhile True:\n    open(sys.argv[1], 'a').write('x\\n')\n    time.sleep(0.05)\n"
    )
    child, orphan = tmp_path / "child", tmp_path / "orphan"
    start = f"{sys.executable} {beat}"
    script = tmp_path / "agent.sh"
    script.write_text(f"{start} {child} &\nsh -c '{start} {orphan} & sleep 2.5'\ntouch {tmp_path}/ready\nsleep 100\n")
    recipe = tmp_path / "recipe.py"
    recipe.write_text(f"from mickro_factory import *\nflow = Flow(Check('c', 'sh {script}'))\n")
    command = [
        sys.executable,
        "-m",
        "mickro_factory",
        "--home",
        str(tmp_path / "home"),
        "run",
        str(recipe),
        "--in-place",
    ]
    process = subprocess.Popen(command, cwd=repo, start_new_session=True)
    wait_for((tmp_path / "ready").exists)
    process.kill()
    process.wait()
    time.sleep(1)
    counts = len(lines(child)), len(lines(orphan))
    time.sleep(0.4)
    assert all(counts) and (len(lines(child)), len(lines(orphan))) == counts
