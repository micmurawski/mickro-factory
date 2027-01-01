"""The same agent, whichever harness runs it.

A recipe says which harness it wants, which skill its agent should use and which tools it may
use; this builds the agent for it. Claude Code and OpenCode load skills from a directory, so they
get the plugin's; the other harnesses have no plugin, so they get the skill's text in their prompt,
and the tools as the permissions their tool understands.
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

# Claude Code's tool names, and what each harness calls them. OpenCode may read and edit the
# workspace anyway; a rule for it here would lift the harness's guard on .env files.
ANTIGRAVITY = {
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "write_file",
    "WebFetch": "read_url",
    "WebSearch": "read_url",
}
OPENCODE = {
    "WebSearch": "websearch",
    "WebFetch": "webfetch",
}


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

    Codex cannot restrict the commands it runs, so its sandbox is what bounds it.
    """
    name = (harness or chosen()).strip().lower()
    if skill and plugin and skill not in _skills(plugin):
        raise ValueError(f"No skill {skill!r} in {plugin}. It has: {', '.join(_skills(plugin)) or 'none'}")
    tools = list(dict.fromkeys(allowed))
    if skill and "Skill" not in tools:
        tools.append("Skill")
    if name == "claude":
        names = [f"{_namespace(plugin)}:{skill}"] if skill and plugin else ([skill] if skill else [])
        return Claude(
            model=model,
            plugins=[plugin] if plugin else [],
            skills=names,
            allowed_tools=tools,
            disallowed_tools=_disallowed(plugin, skill),
        )
    if name == "codex":
        return Codex(model=model, instructions=_skill_text(plugin, skill) if skill else None)
    if name == "antigravity":
        return Antigravity(
            model=model, instructions=_skill_text(plugin, skill) if skill else None, allow=_antigravity(tools)
        )
    if name == "opencode":
        return OpenCode(
            model=model,
            instructions=_opencode_instructions(skill),
            skills=[Path(plugin) / "skills"] if plugin else [],
            permissions=_opencode(tools, skill),
        )
    raise ValueError(f"Unknown harness {name!r}. Use one of: {', '.join(HARNESSES)}")


def _namespace(plugin: str | Path | None) -> str:
    """The name of a Claude Code plugin, which namespaces its skills."""
    if not plugin:
        return ""
    try:
        return str(json.loads((Path(plugin) / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"])
    except (OSError, KeyError, ValueError):
        return ""  # no plugin: Claude finds the skill by its own name


def _skill_text(plugin: str | Path | None, skill: str | None) -> str:
    """The skill's text, without its front matter, for harnesses that have no skills of their own."""
    if not plugin or not skill:
        return ""
    try:
        text = (Path(plugin) / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    return _FRONT.sub("", text).strip()


def _disallowed(plugin: str | Path | None, skill: str | None) -> list[str]:
    """The plugin's other skills, which this agent may not use: it has one skill of its own."""
    if not plugin or not skill:
        return []
    namespace = _namespace(plugin)
    prefix = f"{namespace}:" if namespace else ""
    return [f"Skill({prefix}{name})" for name in _skills(plugin) if name != skill]


def _skills(plugin: str | Path) -> list[str]:
    """The skills a plugin holds."""
    return sorted(path.parent.name for path in Path(plugin).glob("skills/*/SKILL.md"))


def _command(tool: str) -> str | None:
    """The command a tool may run, as "Bash(pytest *)" gives "pytest *"."""
    name, _, rest = tool.partition("(")
    if name != "Bash":
        return None
    if not rest:
        return "*"  # a bare "Bash" is every command
    return rest.removesuffix(")").strip()


def _antigravity(tools: Sequence[str]) -> list[str]:
    """The tools as Antigravity's permission rules."""
    rules = []
    for tool in tools:
        if (command := _command(tool)) is not None:
            rules.append(f"command({command})")
        elif name := ANTIGRAVITY.get(tool):
            rules.append(f"{name}(*)")
    return rules


def _opencode(tools: Sequence[str], skill: str | None) -> list[dict]:
    """The tools as OpenCode's permission rules."""
    rules: list[dict] = []
    for tool in tools:
        if (command := _command(tool)) is not None:
            rules.append({"action": "shell", "resource": command, "effect": "allow"})
        elif action := OPENCODE.get(tool):
            rules.append({"action": action, "resource": "*", "effect": "allow"})
    # Only this agent's skill: the rest are hidden from the model, so it cannot use one by accident.
    rules.append({"action": "skill", "resource": "*", "effect": "deny"})
    if skill:
        rules.append({"action": "skill", "resource": skill, "effect": "allow"})
    return rules


def _opencode_instructions(skill: str | None) -> str:
    """OpenCode loads a skill by itself; this says which one."""
    return f"Use the {skill} skill for this work." if skill else ""
