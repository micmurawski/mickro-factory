"""The same agent, whichever harness runs it.

A recipe says which harness it wants, which skill its agent should use and which tools it may
use; this builds the agent for it. Claude Code loads skills from a plugin, so it gets the plugin
and the skill's name. The other harnesses have no plugin: they get the skill's text in their
prompt, and the tools as the permissions their tool understands.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from pathlib import Path

from .antigravity import Antigravity
from .codex import Codex
from .harness import Claude, Harness
from .opencode import OpenCode

HARNESSES = ("claude", "codex", "antigravity", "opencode")
# The environment variable that says which harness runs the agents.
ENVIRONMENT = "MF_HARNESS"

_FRONT = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def chosen() -> str:
    """The harness the environment asks for, or Claude Code."""
    return (os.environ.get(ENVIRONMENT) or "claude").strip().lower()


def agent(
    skill: str | None = None,
    *,
    harness: str | None = None,
    plugin: str | Path | None = None,
    allowed: Sequence[str] = (),
    model: str | None = None,
) -> Harness:
    """An agent for `harness`, with `skill` from `plugin` and the tools in `allowed`.

    harness   claude, codex, antigravity or opencode; the MF_HARNESS variable, else claude
    skill     the name of a skill in the plugin, e.g. "tdd"; each agent gets one
    plugin    the directory that holds the skills
    allowed   the tools the agent may use, as Claude Code names them: "Read", "Bash(pytest *)"
    model     the model to run, as each tool names it

    Claude Code reads the skill from the plugin; the other harnesses get its text in the prompt.
    Tools the harness has no permission for are left out: Codex cannot restrict commands, so its
    sandbox is what bounds it.
    """
    name = (harness or chosen()).strip().lower()
    tools = list(dict.fromkeys(allowed))
    if skill and "Skill" not in tools:
        tools.append("Skill")
    if name == "claude":
        names = [f"{_plugin_name(plugin)}:{skill}"] if skill and plugin else ([skill] if skill else [])
        return Claude(model=model, plugins=[plugin] if plugin else [], skills=names, allowed_tools=tools)
    if name == "codex":
        return Codex(model=model, instructions=_skill_text(plugin, skill) if skill else None)
    if name == "antigravity":
        return Antigravity(model=model, instructions=_skill_text(plugin, skill) if skill else None, allow=_agy(tools))
    if name == "opencode":
        return OpenCode(
            model=model,
            instructions=_opencode_instructions(skill),
            skills=[Path(plugin) / "skills"] if plugin else [],
            permissions=_opencode(tools, skill),
        )
    raise ValueError(f"Unknown harness {name!r}. Use one of: {', '.join(HARNESSES)}")


def _plugin_name(plugin: str | Path | None) -> str:
    """The name of a Claude Code plugin, which namespaces its skills."""
    if not plugin:
        return ""
    manifest = Path(plugin) / ".claude-plugin" / "plugin.json"
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8"))["name"])
    except (OSError, KeyError, ValueError):
        return Path(plugin).name


def _skill_text(plugin: str | Path | None, skill: str | None) -> str:
    """The skill's text, without its front matter, for harnesses that have no skills of their own."""
    if not plugin or not skill:
        return ""
    path = Path(plugin) / "skills" / skill / "SKILL.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return _FRONT.sub("", text).strip()


def _command(tool: str) -> str | None:
    """The command a tool may run, as "Bash(pytest *)" gives "pytest *"."""
    name, _, rest = tool.partition("(")
    if name != "Bash" or not rest:
        return None
    return rest.rstrip(")").strip()


def _agy(tools: Sequence[str]) -> list[str]:
    """The tools as Antigravity's permission rules."""
    rules = []
    for tool in tools:
        if (command := _command(tool)) is not None:
            rules.append(f"command({command})")
        elif tool == "Read":
            rules.append("read_file(*)")
    return rules


def _opencode(tools: Sequence[str], skill: str | None) -> list[dict]:
    """The tools as OpenCode's permission rules."""
    actions = {
        "Read": "read",
        "Grep": "grep",
        "Glob": "glob",
        "WebSearch": "websearch",
        "WebFetch": "webfetch",
        "Edit": "edit",
        "Write": "edit",
    }
    rules: list[dict] = []
    for tool in tools:
        if (command := _command(tool)) is not None:
            rules.append({"action": "shell", "resource": command, "effect": "allow"})
        elif (action := actions.get(tool)) is not None:
            rules.append({"action": action, "resource": "*", "effect": "allow"})
    # Only this agent's skill: the rest are hidden from the model, so it cannot use them by accident.
    rules.append({"action": "skill", "resource": "*", "effect": "deny"})
    if skill:
        rules.append({"action": "skill", "resource": skill, "effect": "allow"})
    return rules


def _opencode_instructions(skill: str | None) -> str:
    """OpenCode loads a skill by itself; this says which one."""
    return f"Use the {skill} skill for this work." if skill else ""
