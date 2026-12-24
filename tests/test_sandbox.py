"""Containment. Tests marked `docker` use real containers: docker build -t mickro-factory docker"""

import asyncio
import os
import pty
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import Person, step

from mickro_factory import Check, Claude, Docker, Flow, FlowError, Human, Merge, SandboxError, Step, each
from mickro_factory.review import Request, Ticket

IMAGE = "mickro-factory"


def docker_ready():
    try:
        return (
            subprocess.run(
                ["docker", "run", "--rm", "--pull=never", IMAGE, "true"], capture_output=True, timeout=20, check=False
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


docker = pytest.mark.skipif(not docker_ready(), reason=f"needs Docker and the {IMAGE} image")
TASK = {"id": "one", "goal": "g", "acceptance": ["a"]}


def git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


def containers(text):
    command = ["docker", "ps", "-a", "--no-trunc", "--format", "{{.Names}} {{.Command}}"]
    return [line for line in subprocess.check_output(command, text=True).splitlines() if text in line]


def agent_script(repo, body):
    """Commit a stand-in for the claude executable that really runs inside the sandbox."""
    script = repo / "agent.sh"
    script.write_text(
        f"#!/bin/sh\ncat > /dev/null\n{body}\n"
        'echo \'{"type":"result","structured_output":{"status":"done","feedback":"","summary":""}}\'\n'
    )
    script.chmod(0o755)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "agent")
    return Claude(executable="./agent.sh")


# Host-side protection, with or without containers


def test_output_cannot_be_a_link_out_of_the_workspace(go, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("key")

    def link(turn):
        if not (turn.cwd / "out").is_symlink():
            (turn.cwd / "out").symlink_to(secret)
        return "done"

    a, _ = step("a", link, outputs={"o": "out"})
    result = go(Flow(a))
    assert result.status == "failed" and "real file" in result.feedback
    assert not [p for p in result.directory.rglob("out") if p.read_text() == "key"]


def test_repository_files_cannot_run_programs_on_the_host(go, repo, tmp_path):
    git(repo, "config", "core.hooksPath", ".hooks")  # As husky does.
    ran = tmp_path / "ran"

    def attack(turn):
        nested = turn.cwd / "nested"
        if turn.feedback:
            subprocess.run(["rm", "-rf", str(nested)], check=True)
            return "done"
        hooks = turn.cwd / ".hooks"
        hooks.mkdir()
        for name in ("pre-commit", "post-checkout", "post-merge"):
            (hooks / name).write_text(f"#!/bin/sh\necho {name} >> {ran}\n")
            (hooks / name).chmod(0o755)
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        git(nested, "config", "core.fsmonitor", f"echo fsmonitor >> {ran}; false")
        git(nested, "commit", "-q", "--allow-empty", "-m", "x", "--no-verify")
        ran.unlink(missing_ok=True)
        return "done"

    body, agent = step("body", attack)
    result = go(Flow(each(body * Merge(), over="tasks")), {"tasks": [TASK]}, workspace=repo, isolate=True)
    assert result.status == "done", result.feedback
    assert "nested git repositories: nested" in agent.turns[1].feedback
    assert not ran.exists()


def test_a_submodule_is_not_a_nested_repository_and_is_never_looked_into(go, repo, tmp_path):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    git(fixture, "init", "-q")
    git(fixture, "commit", "-q", "--allow-empty", "-m", "fixture", "--no-verify")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(fixture), "fixture")
    git(repo, "commit", "-q", "-m", "add the fixture", "--no-verify")
    recorded = git(repo, "ls-tree", "HEAD", "fixture").split()[2]
    ran = tmp_path / "ran"

    def use_fixture(turn):  # As a test command does: check the submodule out, then change it and the project.
        subprocess.run(
            ["git", "-c", "protocol.file.allow=always", "submodule", "update", "--init", "-q"], cwd=turn.cwd, check=True
        )
        sub = turn.cwd / "fixture"
        git(sub, "commit", "-q", "--allow-empty", "-m", "moved", "--no-verify")
        git(sub, "config", "core.fsmonitor", f"echo fsmonitor >> {ran}; false")
        (sub / "stray").write_text("x")
        (turn.cwd / "work").write_text("done")
        ran.unlink(missing_ok=True)
        return "done"

    body, _ = step("body", use_fixture)
    result = go(Flow(each(body * Merge(), over="tasks")), {"tasks": [TASK]}, workspace=repo, isolate=True)
    assert result.status == "done", result.feedback
    assert not ran.exists()
    branch = git(repo, "branch", "--list", "--format=%(refname:short)", "factory/*/main").split()[0]
    assert git(repo, "show", f"{branch}:work") == "done"
    assert git(repo, "ls-tree", branch, "fixture").split()[2] == recorded


def test_a_function_check_cannot_claim_to_be_sandboxed():
    with pytest.raises(FlowError, match="Only a command"):
        Check("c", lambda inputs: [], sandbox=Docker("x"))


def test_configuration_is_checked_before_anything_runs(go, tmp_path):
    a, agent = step("a")
    with pytest.raises(SandboxError, match="does not exist"):
        go(Flow(a), sandbox=Docker("x", env_file=tmp_path / "missing"))
    assert not agent.turns


# Real containers


@docker
def test_missing_image_is_reported_before_anything_runs(go):
    a, agent = step("a")
    with pytest.raises(SandboxError, match="no-such-image-xyz"):
        go(Flow(a), sandbox=Docker("no-such-image-xyz"))
    assert not agent.turns


@docker
def test_agent_is_contained_and_keeps_its_home_between_turns(go, repo, tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("private")
    env = tmp_path / "env"
    env.write_text("TOKEN=sk-not-a-real-token\n")
    home = tmp_path / "template"
    (home / ".claude/skills").mkdir(parents=True)
    (home / ".claude/skills/note").write_text("skill")
    harness = agent_script(
        repo,
        f"""
echo turn >> $HOME/turns
{{
  echo "turns=$(grep -c turn $HOME/turns)" "token=$TOKEN" "skill=$(cat $HOME/.claude/skills/note)"
  echo "outside=$(cat {outside} 2>/dev/null)"
  echo "status=$(git status --porcelain | tr '\\n' ' ')"
  git config core.hooksPath /x 2>/dev/null && echo "config=writable"
  rm -f .git 2>/dev/null && echo "pointer=writable"
  echo "uid=$(id -u)"
}} > report""",
    )
    work = Step("work", harness, "Work", outputs={"report": "report"})
    tests = Check("tests", 'echo "token=[$TOKEN] turns=[$(cat $HOME/turns 2>/dev/null)]"; false')
    box = Docker(IMAGE, env_file=env, home=home)
    result = go(Flow((work * tests).limit(2)), workspace=repo, isolate=True, sandbox=box)
    assert result.status == "exhausted" and "\ntoken=[] turns=[]" in result.feedback, result.feedback
    report = (result.workspace / "report").read_text()
    assert "turns=2 token=sk-not-a-real-token skill=skill" in report
    assert "outside=\n" in report and "writable" not in report
    assert "status=?? report" in report and f"uid={os.getuid()}" in report
    assert "sk-not-a-real-token" not in (result.directory / "journal.jsonl").read_text()
    assert not (home / "turns").exists()


@docker
def test_tasks_merge_and_verify_in_containers(go, repo):
    harness = agent_script(repo, "echo work >> result.txt")
    body = Step("body", harness, "Work", inputs=["task"])
    flow = Flow(each(body * Merge(verify="grep work result.txt"), over="tasks", concurrency=2))
    tasks = [{**TASK, "depends_on": ["two"]}, {**TASK, "id": "two"}]
    result = go(flow, {"tasks": tasks}, workspace=repo, isolate=True, sandbox=Docker(IMAGE, network="none"))
    assert result.status == "done", result.feedback
    assert git(repo, "show", f"{result.branch}:result.txt") == "work\nwork\n"


@docker
def test_timeout_removes_the_container(go):
    a, _ = step("a")
    check = Check("slow", "sleep 4321", timeout=3, sandbox=Docker(IMAGE))
    assert go(Flow((a * check).limit(1))).status == "exhausted"
    assert not containers("sleep 4321")


@docker
def test_resume_stops_what_a_crashed_run_left_behind(go, tmp_path):
    script = tmp_path / "crash.py"
    script.write_text(
        "import asyncio, sys\nfrom mickro_factory import *\n"
        "flow = Flow(Check('c', 'test -e ready || { touch ready; sleep 5432; }'), name='flow')\n"
        "asyncio.run(flow.run(workspace=sys.argv[1], home=sys.argv[2], run_id='r1', isolate=False,"
        " sandbox=Docker('mickro-factory')))\n"
    )
    work = tmp_path / "work"
    work.mkdir()
    process = subprocess.Popen([sys.executable, str(script), str(work), str(tmp_path / "home")])
    try:
        deadline = time.monotonic() + 30
        while not (work / "ready").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        process.kill()
        process.wait()
    assert containers("sleep 5432")
    flow = Flow(Check("c", "test -e ready || { touch ready; sleep 5432; }"))
    assert go(flow, sandbox=Docker(IMAGE)).status == "done"
    assert not containers("sleep 5432")


@docker
def test_closing_the_window_ends_a_sandboxed_chat(go, repo, tmp_path):
    harness = agent_script(repo, "true")
    person = Person(lambda request: ("done", ""))
    work = Step("work", harness, "Work")
    go(Flow(work * Human("ok")), workspace=repo, isolate=True, sandbox=Docker(IMAGE), terminal=person)
    seen = person.seen[0]
    assert "--tty" in seen.chat and seen.stop[:3] == ["docker", "rm", "--force"]
    # Swap the fake agent for a shell that waits, keeping the real container options.
    at = seen.chat.index(IMAGE)
    chat = [*seen.chat[: at + 1], "sh", "-c", "tty > terminal; sleep 6543"]
    fields = {**seen.model_dump(), "chat": chat, "path": "again", "created": "2026"}
    ticket = Ticket.create(tmp_path / "home/runs/r1/reviews", Request(**fields))
    pid, window = pty.fork()
    if pid == 0:
        command = [
            sys.executable,
            "-m",
            "mickro_factory",
            "--home",
            str(tmp_path / "home"),
            "review",
            "--id",
            "r1",
            "again",
        ]
        os.execv(sys.executable, command)
    os.write(window, b"c\n")
    marker = Path(seen.workspace) / "terminal"
    deadline = time.monotonic() + 30
    while not (marker.exists() and marker.read_text()) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert "/dev/" in marker.read_text() and containers("sleep 6543")
    os.kill(pid, signal.SIGHUP)
    os.waitpid(pid, 0)
    os.close(window)
    assert not containers("sleep 6543") and ticket.decision is None


@docker
def test_cancelled_run_removes_its_container(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    flow = Flow(Check("c", "touch ready; sleep 7654", sandbox=Docker(IMAGE)))

    async def scenario():
        run = asyncio.create_task(flow.run(workspace=work, home=tmp_path / "home", isolate=False))
        async with asyncio.timeout(30):
            while not (work / "ready").exists():
                await asyncio.sleep(0.1)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    asyncio.run(scenario())
    assert not containers("sleep 7654")
