"""The permission mode of a run: where it applies, and what resuming with another one changes."""

import json
import os

import pytest
from conftest import step

from mickro_factory import Flow, FlowError
from mickro_factory.cli import main
from mickro_factory.review import Request, Ticket

RECIPE = """
from pathlib import Path
from mickro_factory import Flow, Reply, Scripted, Step

def work(turn):
    with open({log!r}, "a") as log:
        log.write(turn.permissions + "\\n")
    return Reply("done" if Path({ready!r}).exists() else "blocked")

factory = Flow(Step("work", Scripted(work), "Do it."))
"""


def test_turns_carry_the_mode_and_unsafe_on_the_host_is_noted(go, capsys):
    work, agent = step("work")
    go(Flow(work))
    assert "unsafe" not in capsys.readouterr().err
    go(Flow(work), run_id="r2", permissions="unsafe")
    assert [turn.permissions for turn in agent.turns] == ["safe", "unsafe"]
    assert "without a sandbox" in capsys.readouterr().err
    with pytest.raises(FlowError, match="safe, auto, unsafe"):
        go(Flow(work), run_id="r3", permissions="yolo")


def test_resume_keeps_the_mode_or_changes_it(repo, tmp_path, monkeypatch):
    log, ready, recipe = tmp_path / "log", tmp_path / "ready", tmp_path / "recipe.py"
    recipe.write_text(RECIPE.format(log=str(log), ready=str(ready)))
    monkeypatch.chdir(repo)
    home = tmp_path / "home"
    launch = home / "runs" / "r" / "launch.json"
    resume = ["--home", str(home), "resume", "--id", "r", "--quiet"]
    main(["--home", str(home), "run", str(recipe), "--id", "r", "--permissions", "auto", "--quiet"])
    assert json.loads(launch.read_text())["permissions"] == "auto"
    main(resume)
    assert json.loads(launch.read_text())["permissions"] == "auto"

    old = json.loads(launch.read_text())
    del old["permissions"]  # a run started by an earlier version
    launch.write_text(json.dumps(old))
    main(resume)
    assert json.loads(launch.read_text())["permissions"] == "safe"
    main([*resume, "--permissions", "unsafe"])
    assert json.loads(launch.read_text())["permissions"] == "unsafe"
    assert log.read_text().split()[0] == "auto"


def test_a_waiting_request_gets_the_new_command(tmp_path):
    def request(mode):
        return Request(run_id="r", path="a", cause="c", kind="interactive", workspace="/", start=["x", mode])

    ticket = Ticket.create(tmp_path, request("safe"))
    created = ticket.request.created
    os.utime(ticket.file, (1000, 1000))
    again = Ticket.create(tmp_path, request("auto"))
    assert again.request.start == ["x", "auto"] and again.request.created == created
    assert again.file.stat().st_mtime == 1000, "it still counts from when it was first asked"
    assert [file.name for file in tmp_path.iterdir()] == [ticket.file.name]

    again.decide("done")
    assert Ticket.create(tmp_path, request("unsafe")).request.start == ["x", "auto"], "an answered one is kept"
