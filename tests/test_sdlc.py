"""The SDLC starter (src/mickro_factory/starters/sdlc, linked as examples/sdlc): wiring, its prompts, and the skills its agents are given."""

import json
import re
import runpy
from pathlib import Path

from sdlc import factory as sdlc

from mickro_factory import Claude, Codex, Step, Turn

RECIPE = Path(__file__).resolve().parents[1] / "src" / "mickro_factory" / "starters" / "sdlc" / "factory.py"


def test_recipe_is_wired_correctly():
    produced = sdlc.factory.validate({"idea": "x"})
    assert {"requirements", "spec", "tasks", "pr", "release"} <= set(produced)
    assert "**Interfaces:**" in sdlc.Plan.outputs["tasks"].describe()


def test_every_prompt_file_is_used_once():
    used = [step.prompt for step in sdlc.factory.walk() if isinstance(step, Step)]
    for name in sdlc.prompts:
        found = [prompt for prompt in used if sdlc.prompts[name] in prompt]
        assert len(found) == 1, name
    assert all(prompt.strip() == prompt and prompt for prompt in used)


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
        allowed = (
            next(arg for arg in args if arg.startswith("--allowedTools=")).removeprefix("--allowedTools=").split(",")
        )
        assert len(step.harness.skills) <= 1, f"{step.name} has more than one skill"
        assert ("Skill" in allowed) == bool(step.harness.skills), step.name


def test_every_prompt_names_a_skill_its_agent_has():
    """A prompt that names a skill the agent does not have sends it after a tool it lacks."""
    installed = {path.parent.name for path in sdlc.PLUGIN.glob("skills/*/SKILL.md")}
    for step in agents():
        named = {name for name in installed if re.search(rf"\b{re.escape(name)}\b skill", step.prompt)}
        skills = {skill.split(":")[1] for skill in step.harness.skills}
        assert named <= skills, f"{step.name} names {named - skills}"


def test_the_agents_that_run_checks_are_told_which():
    told = {step.name for step in agents() if sdlc.CHECKS in step.prompt}
    assert told == {"code", "harden", "branch-review"}
    assert sdlc.TESTS in sdlc.CHECKS and sdlc.LINT in sdlc.CHECKS


def test_plugin_has_no_links_or_files_outside_it():
    for path in Path(sdlc.PLUGIN).rglob("*"):
        assert not path.is_symlink(), path


def test_the_harness_can_be_another_one(monkeypatch):
    monkeypatch.setenv("MF_HARNESS", "codex")
    recipe = runpy.run_path(str(RECIPE))
    harnesses = [unit.harness for unit in recipe["factory"].walk() if getattr(unit, "harness", None)]
    assert harnesses and all(isinstance(harness, Codex) for harness in harnesses)
    assert recipe["HARNESS"] == "codex"
