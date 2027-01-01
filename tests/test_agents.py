"""The same agent, whichever harness runs it."""

from pathlib import Path

import pytest

from mickro_factory import HARNESSES, Antigravity, Claude, Codex, OpenCode, agent
from mickro_factory.agents import chosen

PLUGIN = "src/mickro_factory/starters/sdlc/plugin"


def test_claude_code_gets_the_plugin_and_the_skill():
    harness = agent("tdd", harness="claude", plugin=PLUGIN, allowed=["Read", "Bash(pytest *)"])
    assert isinstance(harness, Claude)
    assert harness.plugins == [PLUGIN]
    assert harness.skills == ["sdlc:tdd"]
    assert harness.allowed_tools == ["Read", "Bash(pytest *)", "Skill"]


def test_an_agent_may_not_use_the_other_skills():
    """The plugin holds them all; the agent has one of them."""
    claude = agent("tdd", harness="claude", plugin=PLUGIN)
    installed = {path.parent.name for path in Path(PLUGIN).glob("skills/*/SKILL.md")}
    assert set(claude.disallowed_tools) == {f"Skill(sdlc:{name})" for name in installed - {"tdd"}}
    assert agent(harness="claude", plugin=PLUGIN).disallowed_tools == []  # no skill, nothing to deny


def test_the_other_harnesses_get_the_skill_in_their_prompt():
    codex = agent("tdd", harness="codex", plugin=PLUGIN, allowed=["Bash(pytest *)"])
    assert isinstance(codex, Codex)
    assert "Test-Driven Development" in codex.instructions and "---" not in codex.instructions
    agy = agent("tdd", harness="antigravity", plugin=PLUGIN, allowed=["Bash(pytest *)", "Read"])
    assert isinstance(agy, Antigravity)
    assert "Test-Driven Development" in agy.instructions
    assert agy.allow == ["command(pytest *)", "read_file(*)"]
    opencode = agent("tdd", harness="opencode", plugin=PLUGIN, allowed=["Bash(pytest *)", "Read"])
    assert isinstance(opencode, OpenCode)
    assert opencode.skills == [Path(PLUGIN) / "skills"]
    assert opencode.permissions == [
        {"action": "shell", "resource": "pytest *", "effect": "allow"},
        {"action": "skill", "resource": "*", "effect": "deny"},
        {"action": "skill", "resource": "tdd", "effect": "allow"},
    ]
    assert "tdd" in opencode.instructions


def test_the_environment_says_which_harness_runs_the_agents(monkeypatch):
    monkeypatch.setenv("MF_HARNESS", "Codex")
    assert chosen() == "codex"
    assert isinstance(agent(harness=None), Codex)
    monkeypatch.setenv("MF_HARNESS", "opencode")
    assert isinstance(agent(), OpenCode)
    monkeypatch.delenv("MF_HARNESS")
    assert isinstance(agent(), Claude)


def test_an_agent_without_a_skill_has_none_to_use():
    opencode = agent(harness="opencode", plugin=PLUGIN, allowed=["Read"])
    assert opencode.permissions == [{"action": "skill", "resource": "*", "effect": "deny"}]


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_skill_the_plugin_does_not_have_is_refused(harness):
    """Otherwise the agent would work without it, and nobody would know."""
    with pytest.raises(ValueError, match="No skill 'tddd'.*tdd"):
        agent("tddd", harness=harness, plugin=PLUGIN)


def test_an_unknown_harness_is_refused():
    with pytest.raises(ValueError, match="Unknown harness"):
        agent(harness="gemini")
