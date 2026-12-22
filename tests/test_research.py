"""The research starter (src/mickro_factory/starters/research, linked as examples/research)."""

import asyncio
import re
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

import mickro_factory
from mickro_factory import Claude, Codex, Reply, Scripted, Step
from mickro_factory.review import pending

RECIPE = Path(__file__).resolve().parents[1] / "src" / "mickro_factory" / "starters" / "research" / "factory.py"


@pytest.fixture
def research():
    return SimpleNamespace(**runpy.run_path(str(RECIPE)))


def test_recipe_is_wired_correctly(research):
    produced = research.factory.validate()
    assert {"brief", "report"} | {f"questions-{n}" for n in (1, 2, 3)} | {f"critique-{n}" for n in (1, 2, 3)} <= set(
        produced
    )
    assert "**Angle:**" in research.layers[0][0].outputs["questions-1"].describe()
    assert list(research.layers[0][0].routes) == [] and list(research.layers[1][0].routes) == ["enough"]


def test_every_prompt_file_is_used_and_filled(research):
    steps = [unit for unit in research.factory.walk() if isinstance(unit, Step)]
    for name in research.prompts:
        assert any(research.prompts[name].split("\n")[-1] in step.prompt for step in steps), name
    assert not [step.name for step in steps if re.search(r"\{[a-z_]+\}", step.prompt)]
    assert "layer 2 of at most 3" in next(s.prompt for s in steps if s.name == "direct-2")


def test_agents_may_search_the_web_and_use_the_plugin_skills(research):
    agents = [unit for unit in research.factory.walk() if isinstance(getattr(unit, "harness", None), Claude)]
    installed = {path.parent.name for path in research.PLUGIN.glob("skills/*/SKILL.md")}
    used = {skill.split(":")[1] for agent in agents for skill in agent.harness.skills}
    assert used == installed == {"sourcing", "challenging"}
    for agent in agents:
        assert {"WebSearch", "WebFetch"} <= set(agent.harness.allowed_tools), agent.name
        assert len(agent.harness.skills) <= 1, f"{agent.name} has more than one skill"
        assert not [tool for tool in agent.harness.allowed_tools if tool.startswith("Bash")], agent.name


NOTES = "# Q\n\n## Answer\nYes.\n\n## Claims\n- It is so [S1]\n\n## Sources\n{sources}\n"


def test_sourced_needs_notes_with_enough_distinct_urls(research, tmp_path):
    check = SimpleNamespace(workspace=tmp_path, artifacts={"task": {"id": "q1"}})
    sourced = research.sourced(2)
    assert sourced(check) == ["Write your notes to research/layer-2/q1.md"]
    notes = tmp_path / "research" / "layer-2" / "q1.md"
    notes.parent.mkdir(parents=True)
    notes.write_text(NOTES.format(sources="- [S1] https://a.org/x\n- [S2] https://a.org/x"))
    assert sourced(check) == ["'## Sources' lists 1 distinct URLs; find at least 3"]
    notes.write_text(NOTES.format(sources="\n".join(f"- [S{n}] (https://s{n}.org/p)" for n in range(3))))
    assert sourced(check) == []
    leads = "- [S1] https://a.org\n- [S2] https://b.org\n\n## Leads\n- https://c.org"
    notes.write_text(NOTES.format(sources=leads))  # a URL under Leads is not a source
    assert sourced(check) == ["'## Sources' lists 2 distinct URLs; find at least 3"]


def test_cited_needs_every_citation_listed_with_a_url(research, tmp_path):
    check = SimpleNamespace(workspace=tmp_path, artifacts={})
    assert research.cited(check) == ["Write REPORT.md"]
    report = tmp_path / "REPORT.md"
    report.write_text("# R\nNothing cited.\n")
    assert research.cited(check) == ["The report cites nothing: mark claims with [n]"]
    report.write_text("# R\nA [1]. B [2].\n\n## Sources\n1. A, x, 2025, https://a.org\n2. B, no link\n")
    assert research.cited(check) == ["[2] is cited but not listed with a URL under '## Sources'"]
    report.write_text("# R\nA [1].\n\n## Sources\n1. A, x, 2025, https://a.org\n")
    assert research.cited(check) == []
    listed = "".join(f"{n}. S{n}, x, 2025, https://s{n}.org\n" for n in (1, 2, 3))
    report.write_text(f"# R\nAs of [2025], A [1, 3] and B [2-3].\n\n## Sources\n{listed}")
    assert research.cited(check) == []  # lists and ranges count; a year does not
    report.write_text(f"# R\nA [1, 4] and B [2–5].\n\n## Sources\n{listed}")
    assert research.cited(check) == [f"[{n}] is cited but not listed with a URL under '## Sources'" for n in (4, 5)]
    assert research.citations("[1-3] [7,8] [1999] [x]") == {1, 2, 3, 7, 8}


def sources(count):
    return "\n".join(f"- [S{n}] Source {n}, https://example.org/{n}" for n in range(count))


class Researchers:
    """Scripted agents for every step of the recipe, dispatched by step name."""

    QUESTIONS = "# Layer\n\n" + "".join(
        f"## {id}\n\nWhat about {id}?\n\n**Acceptance:**\n- two sources\n\n**Angle:** sceptic\n\n**Depends on:** none\n\n"
        for id in ("cost", "risk")
    )

    def __init__(self):
        self.turns = []

    def __call__(self, turn):
        self.turns.append(turn)
        name, cwd = turn.step.rsplit("/", 1)[-1], turn.cwd
        if name == "direct-2":
            return Reply("enough", summary="The brief is answered")
        if name == "direct-1":
            (cwd / "research" / "layer-1").mkdir(parents=True, exist_ok=True)
            (cwd / "research" / "layer-1" / "questions.md").write_text(self.QUESTIONS)
        elif name == "explore-1":
            task = turn.inputs["task"]
            first = not turn.feedback
            path = cwd / "research" / "layer-1" / f"{task['id']}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(NOTES.format(sources=sources(1 if first else 3)))  # too few sources at first
        elif name == "challenge-1":
            (cwd / "research" / "layer-1" / "CHALLENGE.md").write_text("## Verdicts\n## Gaps\n## Assessment\n")
        elif name == "report":
            cited = "[1]" if turn.feedback else "[2]"  # cites a missing source at first
            (cwd / "REPORT.md").write_text(f"# Answer\nIt is so {cited}.\n\n## Sources\n1. A, B, 2025, https://a.org\n")
        return Reply("done", summary=f"{name} done")


class Reader:
    """A person who writes the brief in the interview and approves the report."""

    def __init__(self, home):
        self.home = home

    def open(self, command, *, cwd, title):
        ticket = pending(self.home)[0]
        if ticket.request.kind == "interactive":
            (cwd / "research").mkdir(exist_ok=True)
            (cwd / "research" / "BRIEF.md").write_text("# Brief\nIs it so?\n")
        ticket.decide("done")


def test_a_run_explores_challenges_stops_when_enough_and_reports(repo, tmp_path, monkeypatch):
    agents = Researchers()
    monkeypatch.setattr(mickro_factory.agents, "Claude", lambda **options: Scripted(agents, chat=["chat"]))
    research = SimpleNamespace(**runpy.run_path(str(RECIPE)))
    home = tmp_path / "home"

    run = research.factory.run(workspace=repo, home=home, run_id="r1", terminal=Reader(home), progress=False)
    result = asyncio.run(asyncio.wait_for(run, 60))

    assert result.status == "done", result.feedback
    done = [turn.step.rsplit("/", 1)[-1] for turn in agents.turns]
    assert done.count("explore-1") == 4  # two questions, each sent back once for sources
    assert "challenge-1" in done and "direct-2" in done
    assert not {"explore-2", "challenge-2", "direct-3"} & set(done)  # the director said enough
    assert done.count("report") == 2 and done.count("audit") == 1
    work = result.workspace
    assert {path.name for path in (work / "research" / "layer-1").iterdir()} == {
        "questions.md",
        "cost.md",
        "risk.md",
        "CHALLENGE.md",
    }
    assert "[1]" in (work / "REPORT.md").read_text()


def test_the_harness_can_be_another_one(monkeypatch):
    monkeypatch.setenv("MF_HARNESS", "codex")
    recipe = SimpleNamespace(**runpy.run_path(str(RECIPE)))
    harnesses = [unit.harness for unit in recipe.factory.walk() if getattr(unit, "harness", None)]
    assert harnesses and all(isinstance(harness, Codex) for harness in harnesses)
    assert recipe.HARNESS == "codex"


def test_new_copies_the_research_starter_that_checks(tmp_path, monkeypatch, capsys):
    from mickro_factory.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["new", "study", "--starter", "research"]) == 0
    assert "from the research starter" in capsys.readouterr().out
    assert (tmp_path / "study" / "plugin" / "skills" / "challenging" / "SKILL.md").is_file()
    assert main(["--home", str(tmp_path / "home"), "check", "study/factory.py"]) == 0
    assert "research: ok" in capsys.readouterr().err
