"""The SDLC recipe in examples/: wiring, and the skills its agents are given."""

import json
import re
from pathlib import Path

import sdlc

from mickro_factory import Claude, Turn


def test_recipe_is_wired_correctly():
    produced = sdlc.factory.validate({"idea": "x"})
    assert {"requirements", "spec", "tasks", "pr", "release"} <= set(produced)
    assert "**Interfaces:**" in sdlc.Plan.outputs["tasks"].describe()


def agents():
    return [unit for unit in sdlc.factory.walk() if isinstance(getattr(unit, "harness", None), Claude)]


def test_every_skill_an_agent_uses_is_in_the_plugin():
    plugin = json.loads((sdlc.PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    sources = (sdlc.PLUGIN / "SOURCES.md").read_text()
    used = {skill for step in agents() for skill in step.harness.skills}
    assert used, "no step uses a skill"
    for skill in used:
        namespace, name = skill.split(":")
        assert namespace == plugin["name"]
        text = (sdlc.PLUGIN / "skills" / name / "SKILL.md").read_text()
        assert re.search(rf"^name: {re.escape(name)}$", text, re.MULTILINE), skill
        assert f"`{name}`" in sources, f"{name} is not credited in SOURCES.md"
    installed = {path.parent.name for path in sdlc.PLUGIN.glob("skills/*/SKILL.md")}
    assert installed - {name.split(":")[1] for name in used} == set(), "a skill is installed but never used"
    assert len(list((sdlc.PLUGIN / "licenses").iterdir())) == 3


def test_agents_load_the_plugin_and_may_invoke_skills(tmp_path):
    turn = Turn(step="x", prompt="", cwd=tmp_path, session_id="s", resume=False, outcomes=("done",), launcher=None)
    for step in agents():
        args = step.harness._options(turn)
        assert args[args.index("--plugin-dir") + 1] == str(sdlc.PLUGIN)
        allowed = next(arg for arg in args if arg.startswith("--allowedTools="))
        assert "Skill" in allowed.removeprefix("--allowedTools=").split(","), step.name


def test_plugin_has_no_links_or_files_outside_it():
    for path in Path(sdlc.PLUGIN).rglob("*"):
        assert not path.is_symlink(), path
