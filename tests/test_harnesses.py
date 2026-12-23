"""Codex, Antigravity and OpenCode, driven through stand-ins for their CLIs that print recorded output."""

import asyncio
import json
import os
import sys
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from mickro_factory import Antigravity, Claude, Codex, OpenCode, Turn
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

# Recorded from opencode 2.2.7 (`opencode run --standalone --format json --session ses_...`).
OPENCODE_OK = """{"type":"step_start","timestamp":1797949689094,"sessionID":"ses_id-1","part":{"id":"prt_1","sessionID":"ses_id-1","messageID":"msg_1","type":"step-start"}}
{"type":"tool_use","timestamp":1797949695175,"sessionID":"ses_id-1","part":{"partID":"prt_2","sessionID":"ses_id-1","messageID":"msg_1","type":"tool","tool":"write","state":{"status":"completed","input":{"path":"a.py"},"output":"Created file successfully: a.py"}}}
{"type":"text","timestamp":1797949698513,"sessionID":"ses_id-1","part":{"id":"prt_3","sessionID":"ses_id-1","messageID":"msg_1","type":"text","text":"{\\"status\\":\\"done\\",\\"feedback\\":\\"\\",\\"summary\\":\\"pong\\"}","time":{"start":1797949698401,"end":1797949698513}}}
{"type":"step_finish","timestamp":1797949698518,"sessionID":"ses_id-1","part":{"id":"prt_4","sessionID":"ses_id-1","messageID":"msg_1","type":"step-finish","reason":"stop","cost":0.42,"tokens":{"input":4497,"output":4,"reasoning":0,"cache":{"read":4480,"write":0}}}}"""


def fake(path, output, code=0, error=False):
    """An executable that records its arguments, its environment and stdin, then prints `output`."""
    stream = ">&2" if error else ""
    path.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > args\nprintf '%s' \"$OPENCODE_CONFIG\" > config\ncat > stdin\n"
        f"cat <<'EOF'{stream}\n{output}\nEOF\nexit {code}\n"
    )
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

    opencode = fake(tmp_path / "opencode", OPENCODE_OK)
    for lines, start, chat in [commands(OpenCode(executable=opencode), "auto")]:
        assert "--auto" in "\n".join(lines) and "--auto" in start[2]
    for lines, start, chat in [commands(OpenCode(executable=opencode), "safe")]:
        assert "--auto" not in "\n".join(lines) and "--auto" not in start[2]


def test_opencode_answers_and_counts_what_it_spent(tmp_path):
    events = []
    opencode = OpenCode(
        model="opencode/grok-code",
        agent="build",
        instructions="Be brief.",
        skills=[tmp_path / "skills"],
        permissions=[{"action": "shell", "resource": "pytest *", "effect": "allow"}],
        executable=fake(tmp_path / "opencode", OPENCODE_OK),
    )
    reply = asyncio.run(opencode.run(make_turn(tmp_path, events=events)))
    assert (reply.status, reply.summary, reply.cost_usd) == ("done", "pong", pytest.approx(0.42))
    assert (reply.tokens_in, reply.tokens_out) == (4497 + 4480, 4)  # what it read, cached or not
    first = args(tmp_path)
    assert first[0] == "run" and first[first.index("--format") + 1] == "json"
    assert first[first.index("--session") + 1] == "ses_id-1"  # the factory's id, with the prefix OpenCode wants
    assert first[first.index("--model") + 1] == "opencode/grok-code" and "--agent" in first
    assert "Be brief." in "\n".join(first) and "answer with one JSON object" in "\n".join(first)
    assert ("tool", "write  a.py") in events and ("result", "Created file successfully: a.py") in events
    assert not any(kind == "text" for kind, _ in events), "the final answer is not shown as text"


def test_opencode_gets_its_own_configuration(tmp_path):
    opencode = OpenCode(
        skills=[tmp_path / "skills"],
        permissions=[{"action": "shell", "resource": "pytest *", "effect": "allow"}],
        executable=fake(tmp_path / "opencode", OPENCODE_OK),
    )
    asyncio.run(opencode.run(make_turn(tmp_path)))
    path = Path((tmp_path / "config").read_text().strip())
    assert path.is_file(), "the configuration is written where the agent can read it"
    config = json.loads(path.read_text())
    assert config["skills"] == [str(tmp_path / "skills")]
    assert {"action": "shell", "resource": "pytest *", "effect": "allow"} in config["permissions"]
    assert {"action": "*", "resource": "*", "effect": "ask"} in config["permissions"]  # safe asks first
    assert {"action": "read", "resource": "*.env", "effect": "ask"} in config["permissions"]


def test_opencode_failures(tmp_path):
    turn = make_turn(tmp_path)
    with pytest.raises(RuntimeError, match="no provider"):
        asyncio.run(
            OpenCode(executable=fake(tmp_path / "opencode", "no provider configured", code=1, error=True)).run(turn)
        )
    limit = '{"type":"error","sessionID":"ses_x","error":{"type":"provider.free-limit","message":"Free usage limit reached."}}'
    with pytest.raises(UsageLimitReached):
        asyncio.run(OpenCode(executable=fake(tmp_path / "opencode", limit, code=1)).run(turn))
    busy = (
        '{"type":"error","sessionID":"ses_x","error":{"type":"api","message":"stream disconnected before completion"}}'
    )
    with pytest.raises(TransientError):
        asyncio.run(OpenCode(executable=fake(tmp_path / "opencode", busy, code=1)).run(turn))
    prose = '{"type":"text","sessionID":"ses_x","part":{"type":"text","text":"Hi"}}\n'
    reply = asyncio.run(OpenCode(executable=fake(tmp_path / "opencode", prose)).run(turn))
    assert reply.status == "failed"


def test_opencode_continues_its_conversation_and_keeps_its_configuration(tmp_path):
    turn = make_turn(tmp_path)
    opencode = OpenCode(skills=[tmp_path / "skills"], executable="opencode")
    assert opencode.conversation(turn) == "ses_id-1"
    command = opencode.chat_command(turn)
    assert command[0] == "/bin/sh" and "--session" in command[2] and "ses_id-1" in command[2]
    assert "OPENCODE_CONFIG=" in command[2]  # the chat has the configuration too
    started = opencode.start_command(turn)
    assert "--prompt" in started[2] and "hello" in started[2]
    assert "JSON" not in started[2]  # a person is there: the agent must talk, not answer at once
    assert f"PWD={tmp_path}" in started[2] and f"PWD={tmp_path}" in command[2]


def test_opencode_works_in_the_workspace_and_not_where_fac_was_started(tmp_path, monkeypatch):
    """OpenCode believes PWD over the directory it is started in."""
    monkeypatch.setenv("PWD", "/somewhere/else")
    program = tmp_path / "opencode"  # not a shell script: a shell corrects PWD by itself
    program.write_text(f"#!{sys.executable}\nimport os\nopen('pwd', 'w').write(os.environ['PWD'])\n")
    program.chmod(0o755)
    turn = make_turn(tmp_path)
    asyncio.run(OpenCode(executable=str(program)).run(turn))
    assert (tmp_path / "pwd").read_text() == str(turn.cwd)


def effect(opencode, turn, action, resource):
    """What OpenCode decides: the last rule that matches."""
    rules = opencode._config(turn).get("permissions", [])
    found = [r for r in rules if fnmatchcase(action, r["action"]) and fnmatchcase(resource, r["resource"])]
    return found[-1]["effect"] if found else None


def test_opencode_in_safe_mode_may_read_and_edit_its_workspace_and_little_else(tmp_path):
    turn = make_turn(tmp_path)
    opencode = OpenCode(
        skills=[tmp_path / "skills"], permissions=[{"action": "shell", "resource": "pytest *", "effect": "allow"}]
    )
    for action in ("read", "glob", "grep", "edit", "skill", "subagent"):
        assert effect(opencode, turn, action, "a.py") == "allow", action
    for path in (tmp_path / "a", tmp_path / "skills"):  # an input and a skill: to be read, not changed
        assert effect(opencode, turn, "external_directory", f"{path}/*") == "allow"
        assert effect(opencode, turn, "edit", f"{path}/x.md") == "deny"
    assert effect(opencode, turn, "external_directory", "/etc/*") == "ask"
    assert effect(opencode, turn, "read", ".env") == "ask" and effect(opencode, turn, "read", ".env.example") == "allow"
    assert effect(opencode, turn, "shell", "rm x") == "ask" and effect(opencode, turn, "shell", "pytest -q") == "allow"


def test_opencode_can_be_kept_from_editing(tmp_path):
    turn = make_turn(tmp_path)
    reader = OpenCode(permissions=[{"action": "edit", "resource": "*", "effect": "deny"}])
    planner = OpenCode(agent="plan")
    for mode in ("safe", "auto", "unsafe"):
        turn = replace(turn, permissions=mode)
        assert effect(reader, turn, "edit", "a.py") == "deny", mode
        assert effect(planner, turn, "edit", "a.py") == "deny" and effect(planner, turn, "shell", "rm x") == "ask"
        assert "--auto" not in planner._options(turn)


def test_opencode_answers_with_its_last_message_only(tmp_path):
    turn = make_turn(tmp_path)
    say = lambda message, text: json.dumps({"type": "text", "part": {"messageID": message, "text": text}})
    spent = json.dumps({"type": "step_finish", "part": {"cost": 0.1, "tokens": {"input": 7, "output": 3}}})
    done = '{"status": "done", "feedback": "", "summary": "x"}'

    def run(*lines, code=0):
        return asyncio.run(OpenCode(executable=fake(tmp_path / "opencode", "\n".join(lines), code)).run(turn))

    reply = run(say("1", done), say("2", "I hit the rate limit code: usage limit tests fail."), spent)
    assert reply.status == "failed" and "rate limit code" in reply.feedback  # its words are not OpenCode's error
    assert (reply.tokens_in, reply.tokens_out, reply.cost_usd) == (7, 3, 0.1)  # a failed turn costs too
    assert run(say("1", "Working."), say("2", done), spent).status == "done"
    error = '{"type":"error","error":{"message":"stream disconnected"}}'
    assert run(error, say("1", done)).status == "done"  # a retry that worked
    with pytest.raises(TransientError):
        run(say("1", done), error, code=1)


def test_a_sandbox_of_your_own_need_not_know_about_the_environment(tmp_path):
    class Plain:
        def wrap(self, command, room, *, name, agent, interactive=False):
            return list(command)

        def stop(self, name):
            return None

    turn = make_turn(tmp_path, sandbox=Plain())
    assert asyncio.run(turn.launcher.run(["echo", "hi"])).stdout == "hi\n"


def test_opencode_reports_what_it_spent(tmp_path):
    opencode = OpenCode(executable=fake(tmp_path / "opencode", OPENCODE_OK))
    assert asyncio.run(opencode.run(make_turn(tmp_path))).cost_usd == pytest.approx(0.42)


def test_an_answer_is_the_last_json_object_with_a_status_the_step_allows():
    """A model that shows the format first, or mentions JSON in passing, still answers."""
    from mickro_factory.harness import parse_answer

    assert parse_answer('{"status": "done", "feedback": "", "summary": "ok"}')["summary"] == "ok"
    assert parse_answer('Here:\n```json\n{"status": "done", "summary": "ok"}\n```')["summary"] == "ok"
    shown = 'The format is {"status": "done"}\nMy answer: {"status": "revise", "summary": "no"}'
    assert parse_answer(shown, ("done", "revise"))["status"] == "revise"
    assert parse_answer(shown, ("done",)) is None  # "revise" is not a status this step allows
    assert parse_answer('It printed {"status": "ok"} in the log', ("done",)) is None
    assert parse_answer("no json here") is None
