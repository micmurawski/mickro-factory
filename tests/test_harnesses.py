"""Codex and Antigravity, driven through stand-ins for their CLIs that print recorded output."""

import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from mickro_factory import Antigravity, Claude, Codex, Turn
from mickro_factory.models import TransientError, UsageLimitReached
from mickro_factory.process import Leash
from mickro_factory.sandbox import Docker, Host, Launcher, Room

# Recorded from codex-cli 0.166.0 (`codex exec --json --output-schema ...`).
CODEX_OK = """{"type":"thread.started","thread_id":"01a2883f-c411-7602-bed4-65b793d7e3ec"}
{"type":"item.completed","item":{"id":"item_0","type":"error","message":"Configured service tier is omitted."}}
{"type":"turn.started"}
{"type":"item.started","item":{"id":"item_1","type":"command_execution","command":"bash -lc ls","status":"in_progress"}}
{"type":"item.completed","item":{"id":"item_1","type":"command_execution","command":"bash -lc ls","aggregated_output":"a.py\\n","exit_code":0,"status":"completed"}}
{"type":"item.completed","item":{"id":"item_2","type":"agent_message","text":"{\\"status\\":\\"done\\",\\"feedback\\":\\"\\",\\"summary\\":\\"pong\\"}"}}
{"type":"turn.completed","usage":{"input_tokens":15203,"cached_input_tokens":0,"output_tokens":21,"reasoning_output_tokens":0}}"""

# Recorded from agy 1.5.11 (`agy -p ... --output-format stream-json --json-schema ...`), shortened.
AGY_OK = """{"event":"init","conversation_id":"2aee1a31-c040-4bd4-8835-5592b9e426e9","init":{"cwd":"/w","tools":["run_command"],"permission_mode":"request-review"}}
{"event":"step_update","step_update":{"conversation_id":"2aee1a31-c040-4bd4-8835-5592b9e426e9","step_index":0,"state":"DONE","step_type":"user_input"}}
{"event":"step_update","step_update":{"conversation_id":"2aee1a31-c040-4bd4-8835-5592b9e426e9","step_index":1,"state":"DONE","step_type":"tool","tool_name":"run_command","tool_info":{"name":"run_command","parameters":{"CommandLine":"echo hi"},"output":"hi\\r\\n"}}}
{"event":"step_update","step_update":{"conversation_id":"2aee1a31-c040-4bd4-8835-5592b9e426e9","step_index":2,"state":"DONE","step_type":"agent_response","text_delta":"{\\"feedback\\":\\"\\",\\"status\\":\\"done\\",\\"summary\\":\\"pong\\"}\\n"}}
{"event":"result","result":{"conversation_id":"2aee1a31-c040-4bd4-8835-5592b9e426e9","status":"SUCCESS","response":"{}","num_turns":1,"structured_output":{"feedback":"","status":"done","summary":"pong"},"usage":{"input_tokens":9721,"output_tokens":2292}}}"""


def fake(path, output, code=0):
    """An executable that records its arguments and stdin, then prints `output`."""
    path.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > args\ncat > stdin\ncat <<'EOF'\n{output}\nEOF\nexit {code}\n")
    os.chmod(path, 0o755)
    return str(path)


def make_turn(tmp_path, *, resume=False, sandbox=None, events=None):
    launcher = Launcher(sandbox or Host(), Room("r", tmp_path, tmp_path / "home"), Leash(tmp_path / "lock"), True)
    report = (lambda kind, text: events.append((kind, text))) if events is not None else (lambda kind, text: None)
    return Turn("s", "hello", tmp_path, "id-1", resume, ("done", "blocked"), launcher, (tmp_path / "a",), report=report)


def args(tmp_path):
    return (tmp_path / "args").read_text().splitlines()


def test_codex_runs_and_resumes_its_own_conversation(tmp_path):
    events = []
    codex = Codex(
        model="m", instructions="Be brief.", config={"x.y": True}, executable=fake(tmp_path / "codex", CODEX_OK)
    )
    reply = asyncio.run(codex.run(make_turn(tmp_path, events=events)))
    assert (reply.status, reply.summary, reply.cost_usd) == ("done", "pong", None)  # no price: dollars unknown
    assert (reply.tokens_in, reply.tokens_out) == (15203, 21)
    first = args(tmp_path)
    assert first[0] == "exec" and first[-1] == "-" and (tmp_path / "stdin").read_text() == "hello"
    assert {'sandbox_mode="workspace-write"', 'approval_policy="never"', "x.y=true"} <= set(first)
    assert 'developer_instructions="Be brief."' in first and first[first.index("--model") + 1] == "m"
    schema = json.loads(Path(first[first.index("--output-schema") + 1]).read_text())
    assert schema["properties"]["status"]["enum"] == ["done", "blocked"]
    assert ("tool", "Bash  bash -lc ls") in events and ("result", "a.py") in events
    assert not any(kind == "text" for kind, _ in events), "the final answer is not shown as text"

    turn = make_turn(tmp_path, resume=True)
    asyncio.run(codex.run(turn))
    second = args(tmp_path)
    assert second[:2] == ["exec", "resume"] and second[-2:] == ["01a2883f-c411-7602-bed4-65b793d7e3ec", "-"]
    assert codex.chat_command(turn)[1] == "resume"
    assert codex.chat_command(turn)[-1] == "01a2883f-c411-7602-bed4-65b793d7e3ec"
    assert codex.start_command(turn)[-2:] == ["01a2883f-c411-7602-bed4-65b793d7e3ec", "hello"]
    assert 'approval_policy="on-request"' in codex.start_command(turn)

    (tmp_path / "other").mkdir()
    fresh = make_turn(tmp_path / "other")
    assert codex.chat_command(fresh)[-1] == "--last"
    assert codex.start_command(fresh)[-1] == "hello" and "resume" not in codex.start_command(fresh)


def test_codex_failures(tmp_path):
    turn = make_turn(tmp_path)
    codex = Codex(executable=fake(tmp_path / "codex", "Not logged in", code=1))
    with pytest.raises(RuntimeError, match="Not logged in"):
        asyncio.run(codex.run(turn))
    limit = '{"type":"thread.started","thread_id":"t"}\n{"type":"turn.failed","error":{"message":"You\'ve hit your usage limit."}}'
    with pytest.raises(UsageLimitReached):
        asyncio.run(Codex(executable=fake(tmp_path / "codex", limit, code=1)).run(turn))
    busy = (
        '{"type":"thread.started","thread_id":"t"}\n{"type":"error","message":"stream disconnected before completion"}'
    )
    with pytest.raises(TransientError):
        asyncio.run(Codex(executable=fake(tmp_path / "codex", busy, code=1)).run(turn))
    prose = '{"type":"thread.started","thread_id":"t"}\n{"type":"item.completed","item":{"type":"agent_message","text":"Hi"}}\n{"type":"turn.completed","usage":{}}'
    reply = asyncio.run(Codex(executable=fake(tmp_path / "codex", prose)).run(turn))
    assert reply.status == "failed"


def test_codex_starts_again_when_its_conversation_is_gone(tmp_path):
    script = tmp_path / "codex"
    script.write_text(
        '#!/bin/sh\ncat > /dev/null\necho "$@" >> calls\n'
        'case "$*" in *resume*) echo "no rollout found for thread old" >&2; exit 1;; esac\n'
        f"cat <<'EOF'\n{CODEX_OK}\nEOF\n"
    )
    os.chmod(script, 0o755)
    home = tmp_path / "home" / ".mickro-factory"
    home.mkdir(parents=True)
    (home / "codex-id-1").write_text("old")
    reply = asyncio.run(Codex(executable=str(script)).run(make_turn(tmp_path, resume=True)))
    assert reply.status == "done" and len((tmp_path / "calls").read_text().splitlines()) == 2
    assert (home / "codex-id-1").read_text() == "01a2883f-c411-7602-bed4-65b793d7e3ec"


def test_codex_schema_is_visible_inside_docker(tmp_path):
    turn = make_turn(tmp_path, sandbox=Docker("image"))
    assert str(turn.launcher.home()) == Docker.HOME
    assert make_turn(tmp_path).launcher.home() == tmp_path / "home"


def test_antigravity_runs_and_resumes_its_own_conversation(tmp_path):
    events = []
    agy = Antigravity(
        model="m", effort="low", instructions="Be brief.", allow=["command(pytest)"],
        executable=fake(tmp_path / "agy", AGY_OK),
    )  # fmt: skip
    reply = asyncio.run(agy.run(make_turn(tmp_path, events=events)))
    assert (reply.status, reply.summary, reply.cost_usd) == ("done", "pong", None)
    assert (reply.tokens_in, reply.tokens_out) == (9721, 2292)
    first = args(tmp_path)
    assert first[0] == "--print" and first[1:3] == ["Be brief.", ""] and first[3] == "hello"
    assert first[first.index("--output-format") + 1] == "stream-json"
    assert json.loads(first[first.index("--json-schema") + 1])["required"] == ["status", "feedback", "summary"]
    assert first[first.index("--mode") + 1] == "accept-edits" and first[first.index("--effort") + 1] == "low"
    settings = json.loads(first[first.index("--settings") + 1])
    assert settings == {"permissions": {"allow": ["command(pytest)", f"read_file({tmp_path / 'a'})"]}}
    assert "--conversation" not in first
    assert ("tool", "run_command  echo hi") in events and ("result", "hi") in events
    assert not any(kind == "text" for kind, _ in events), "the final answer is not shown as text"

    turn = make_turn(tmp_path, resume=True)
    asyncio.run(agy.run(turn))
    second = args(tmp_path)
    assert second[second.index("--conversation") + 1] == "2aee1a31-c040-4bd4-8835-5592b9e426e9"
    assert second[1] == "hello", "instructions are given once per conversation"
    assert agy.chat_command(turn)[-2:] == ["--conversation", "2aee1a31-c040-4bd4-8835-5592b9e426e9"]
    assert agy.start_command(turn)[-2:] == ["--prompt-interactive", "hello"]
    (tmp_path / "other").mkdir()
    assert agy.chat_command(make_turn(tmp_path / "other"))[-1] == "--continue"


def test_antigravity_failures(tmp_path):
    turn = make_turn(tmp_path)
    with pytest.raises(RuntimeError, match="authentication required"):
        asyncio.run(Antigravity(executable=fake(tmp_path / "agy", "authentication required", code=1)).run(turn))
    error = '{"event":"result","result":{"conversation_id":"","status":"ERROR","response":"","error":"%s"}}'
    with pytest.raises(UsageLimitReached):
        asyncio.run(Antigravity(executable=fake(tmp_path / "agy", error % "third-party quota reached", 1)).run(turn))
    with pytest.raises(TransientError):
        asyncio.run(Antigravity(executable=fake(tmp_path / "agy", error % "connection reset", 1)).run(turn))
    reply = asyncio.run(Antigravity(executable=fake(tmp_path / "agy", error % "invalid model", 1)).run(turn))
    assert reply.status == "failed" and "invalid model" in reply.feedback


def test_a_price_turns_tokens_into_dollars(tmp_path):
    codex = Codex(price=(1.25, 10), executable=fake(tmp_path / "codex", CODEX_OK))
    reply = asyncio.run(codex.run(make_turn(tmp_path)))
    assert reply.cost_usd == pytest.approx((15203 * 1.25 + 21 * 10) / 1_000_000)
    agy = Antigravity(price=(2, 8), executable=fake(tmp_path / "agy", AGY_OK))
    assert asyncio.run(agy.run(make_turn(tmp_path))).cost_usd == pytest.approx((9721 * 2 + 2292 * 8) / 1_000_000)


def test_a_dollar_budget_says_which_steps_it_cannot_count(tmp_path, capsys):
    from mickro_factory import Flow, Step

    flow = Flow(Step("code", Codex(), "Do it") >> Step("review", Codex(price=(1, 2)), "Check it"))
    options = {"workspace": tmp_path, "isolate": False, "home": tmp_path / "home", "progress": False}
    assert asyncio.run(flow.run(budget_usd=0, **options)).status == "budget"  # stops before any agent starts
    err = capsys.readouterr().err
    assert "Note: code report tokens, not dollars" in err and "review" not in err.split("Note:")[1].split(".")[0]


def test_permissions_of_a_run_reach_every_harness(tmp_path):
    def commands(harness, permissions):
        turn = replace(make_turn(tmp_path), permissions=permissions)
        asyncio.run(harness.run(turn))
        return args(tmp_path), harness.start_command(turn), harness.chat_command(turn)

    answer = '{"type":"result","structured_output":{"status":"done","feedback":"","summary":""}}'
    claude = fake(tmp_path / "claude", answer)
    for permissions, mode in (("safe", "acceptEdits"), ("auto", "auto"), ("unsafe", "bypassPermissions")):
        for command in commands(Claude(executable=claude), permissions):
            assert command[command.index("--permission-mode") + 1] == mode
        for command in commands(Claude(executable=claude, permission_mode="plan"), permissions):
            assert command[command.index("--permission-mode") + 1] == "plan"

    codex = fake(tmp_path / "codex", CODEX_OK)
    for command in commands(Codex(executable=codex), "auto"):
        assert {'approval_policy="on-request"', 'approvals_reviewer="auto_review"'} <= set(command)
        assert 'sandbox_mode="workspace-write"' in command
    for command in commands(Codex(executable=codex), "unsafe"):
        assert {'approval_policy="never"', 'sandbox_mode="danger-full-access"'} <= set(command)
    for command in commands(Codex(executable=codex, sandbox="read-only"), "unsafe"):
        assert 'sandbox_mode="read-only"' in command

    agy, skip = fake(tmp_path / "agy", AGY_OK), "--dangerously-skip-permissions"
    for command in commands(Antigravity(executable=agy), "auto"):
        assert command[command.index("--mode") + 1] == "auto" and skip not in command
    for command in commands(Antigravity(executable=agy, extra_args=[skip]), "unsafe"):
        assert command.count(skip) == 1
    for command in commands(Antigravity(executable=agy, mode="plan"), "unsafe"):
        assert skip not in command
