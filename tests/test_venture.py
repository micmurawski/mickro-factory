"""The venture starter (src/mickro_factory/starters/venture, linked as examples/venture)."""

import asyncio
import json
import re
import runpy
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_backends import bubblewrap, seatbelt

import mickro_factory
from mickro_factory import Bubblewrap, Claude, Codex, Host, Reply, Scripted, Seatbelt, Step
from mickro_factory.review import pending

RECIPE = Path(__file__).resolve().parents[1] / "src" / "mickro_factory" / "starters" / "venture" / "factory.py"


@dataclass(frozen=True)
class Open:
    """Stands in for a local sandbox: the same options, and no confinement."""

    BUILDS_ENV = False
    env_file: str | None = None
    hide: Sequence = ()
    read_only: Sequence = ()
    network: bool = True
    env: Mapping = field(default_factory=dict)

    async def check(self):
        pass

    def wrap(self, command, room, *, name, agent, interactive=False, env=None):
        return list(command)

    def stop(self, name):
        return None

    async def stop_run(self, run):
        pass


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# A solution writes a number; the closer to the answer, the higher its score. The inputs say which data it is.
SOLUTION = (
    "import sys\nfrom pathlib import Path\nkind = Path(sys.argv[1], 'kind').read_text().strip()\nvalue = {value}\n"
)
SOLUTION += "Path(sys.argv[2]).write_text(str(value + int(sys.argv[3]) / 1000))\n"
SCORE = "import sys\nfrom pathlib import Path\nanswer = float(Path(sys.argv[2], 'value').read_text())\n"
SCORE += "print(1 - abs(answer - float(Path(sys.argv[1]).read_text())))\n"


def data(folder, kind):
    for name, text in (("inputs/kind", kind), ("answers/value", "1.0")):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)


@pytest.fixture
def project(repo, tmp_path, monkeypatch):
    """A repository with a baseline and an evaluator, and a holdout outside it."""
    (repo / "solution.py").write_text(SOLUTION.format(value=0))
    data(repo / "evaluator" / "dev", "dev")
    (repo / "evaluator" / "score.py").write_text(SCORE)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "evaluator")
    data(tmp_path / "holdout", "holdout")
    monkeypatch.setenv("MF_HOLDOUT", str(tmp_path / "holdout"))
    monkeypatch.setenv("MICKRO_FACTORY_HOME", str(tmp_path / "home"))
    return repo


def load(monkeypatch, path=RECIPE):
    monkeypatch.syspath_prepend(str(path.parent))
    monkeypatch.delitem(sys.modules, "portfolio", raising=False)
    return SimpleNamespace(**runpy.run_path(str(path)))


IDS = ["a", "b", "c", "d", "e", "f"]


class Company:
    """Scripted agents for the recipe. `acts` maps (id, experiment) to a function of the turn and its folder.

    By default a direction's solution is better the later its id: a scores about 0.1, f about 0.6.
    """

    def __init__(self, acts=None, vetoes=(), tokens=100):
        self.acts, self.vetoes, self.tokens, self.turns = acts or {}, list(vetoes), tokens, []

    @property
    def experiments(self):
        return [(turn.inputs["task"]["id"], turn.step) for turn in self.turns if "experiment" in turn.step]

    def __call__(self, turn):
        self.turns.append(turn)
        name, venture = turn.step.rsplit("/", 1)[-1], turn.cwd / "venture"
        if name == "scout":
            common = {"goal": "g", "acceptance": ["runs"], "hypothesis": "h", "test": "t", "kill_if": "k"}
            (venture / "directions.json").write_text(json.dumps([{"id": id, **common} for id in IDS]))
        elif name.startswith("experiment"):
            id = turn.inputs["task"]["id"]
            folder = venture / "directions" / id
            folder.mkdir(parents=True, exist_ok=True)
            value = 0.1 * (IDS.index(id) + 1)
            (turn.cwd / "solution.py").write_text(SOLUTION.format(value=value))
            for file, text in (
                ("LOG.md", f"- {name}\n"),
                ("LESSONS.md", f"## {id} learned in {name}\n\n- Kind: x\n\n"),
            ):
                with (folder / file).open("a") as handle:
                    handle.write(text)
            if act := self.acts.get((id, name)) or self.acts.get(id):
                reply = act(turn, folder)
                if reply:
                    return Reply(reply, feedback="why", tokens_in=self.tokens)
        elif name == "critic":
            (venture / "vetoes.json").write_text(json.dumps(self.vetoes))
        elif name == "report":
            verdict = (venture / "RESULT.md").read_text().split("\n\n")[1]
            (venture / "REPORT.md").write_text(f"# Report\n\n{verdict if turn.feedback else 'It went well.'}\n")
        return Reply("done", tokens_in=self.tokens)


class Owner:
    """The person: writes the thesis in the interview, and approves everything."""

    def __init__(self, home):
        self.home = home

    def open(self, command, *, cwd, title):
        ticket = pending(self.home)[0]
        if ticket.request.kind == "interactive":
            (cwd / "venture" / "THESIS.md").write_text("# Thesis\n")
        ticket.decide("done")


@pytest.fixture
def play(project, tmp_path, monkeypatch):
    """Run the recipe with a Company; a second call with the same run id resumes it."""

    def run(company, *, edit=None, box=Open, **options):
        monkeypatch.setattr(mickro_factory.agents, "Claude", lambda **_: Scripted(company, chat=["chat"]))
        monkeypatch.setattr(mickro_factory, "Seatbelt", box)
        monkeypatch.setattr(mickro_factory, "Bubblewrap", box)
        path = tmp_path / "recipe" / "factory.py"
        shutil.copytree(RECIPE.parent, path.parent, dirs_exist_ok=True)
        text = RECIPE.read_text()
        for old, new in {"SEEDS = (1, 2, 3, 4, 5)": "SEEDS = (1, 2)", **(edit or {})}.items():  # two are faster
            assert old in text
            text = text.replace(old, new)
        path.write_text(text)
        recipe = load(monkeypatch, path)
        home = tmp_path / "home"
        flow = recipe.factory.run(
            workspace=project, home=home, run_id="r1", terminal=Owner(home), progress=False, **options
        )
        return asyncio.run(asyncio.wait_for(flow, 180))

    return run


def funded(result, number):
    path = result.workspace / "venture" / f"funded-{number}.json"
    return [direction["id"] for direction in json.loads(path.read_text())] if path.exists() else None


def records(result, kind, stage):
    folder = result.workspace.parent.parent / "venture" / kind / stage
    return {path.stem: json.loads(path.read_text()) for path in folder.glob("*.json")}


def venture(result, name):
    return (result.workspace / "venture" / name).read_text()


# The recipe as written ----------------------------------------------------------------------


def test_recipe_is_wired_and_every_prompt_is_used_and_filled(monkeypatch):
    recipe = load(monkeypatch)
    assert {"thesis", "directions", "vetoes", "winner", "report"} <= set(recipe.factory.validate())
    steps = [unit for unit in recipe.factory.walk() if isinstance(unit, Step)]
    for name in recipe.prompts:
        assert any(recipe.prompts[name].split("\n")[-1] in step.prompt for step in steps), name
    for step in steps:
        assert not re.search(r"\{[a-z_]+\}", step.prompt), step.name


def test_the_suggested_budget_leaves_room_for_the_report(monkeypatch, tmp_path, capsys):
    """Reaching the run's budget ends it without a report, so exploration must stop well before."""
    from mickro_factory.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["new", "--starter", "venture"]) == 0
    budget = int(re.search(r"fac run factory/factory.py --budget (\d+)", capsys.readouterr().out)[1])
    assert budget >= load(monkeypatch).LIMIT_USD * 1.2


def test_agents_have_one_skill_and_only_founders_run_any_command(monkeypatch):
    recipe = load(monkeypatch)
    agents = [unit for unit in recipe.factory.walk() if isinstance(getattr(unit, "harness", None), Claude)]
    used = {skill.split(":")[1] for agent in agents for skill in agent.harness.skills}
    assert used == {path.parent.name for path in recipe.PLUGIN.glob("skills/*/SKILL.md")}
    for agent in agents:
        assert len(agent.harness.skills) <= 1
        assert ("Bash" in agent.harness.allowed_tools) == agent.name.startswith("experiment"), agent.name


def test_everything_runs_in_a_sandbox_and_solutions_never_see_the_answers(monkeypatch, tmp_path):
    monkeypatch.setenv("MF_HOLDOUT", str(tmp_path / "holdout"))
    recipe = load(monkeypatch)
    holdout = (tmp_path / "holdout").resolve()
    assert not isinstance(recipe.SANDBOX, Host) and holdout in recipe.SANDBOX.hide
    seen = {}
    for unit in recipe.Validated.walk():
        if unit.name in {"produce", "score"}:
            assert unit.sandbox.network is False
            seen[unit.name] = [path for path in unit.sandbox.read_only if holdout in (path, *Path(path).parents)]
    assert seen == {"produce": [holdout / "inputs"], "score": [holdout]}
    for unit in recipe.factory.walk():
        if box := getattr(unit, "sandbox", None):
            exposed = any(holdout in (path, *Path(path).parents) for path in getattr(box, "read_only", ()))
            assert not exposed or unit.name in seen, unit.name


def test_the_harness_can_be_another_one(monkeypatch):
    monkeypatch.setenv("MF_HARNESS", "codex")
    recipe = load(monkeypatch)
    harnesses = {type(unit.harness) for unit in recipe.factory.walk() if getattr(unit, "harness", None)}
    assert harnesses == {Codex, Scripted}


# Whole runs ---------------------------------------------------------------------------------


def test_a_run_funds_saves_validates_and_merges_only_the_winner(play):
    def untidy(turn, folder):
        """The leader leaves a large file, a cloned repository, and edits what is not its own."""
        (folder / "weights.bin").write_bytes(b"0" * 6_000_000)
        clone = turn.cwd / "clone"
        if not clone.exists():
            clone.mkdir()
            git(clone, "init", "-q")
            (clone / "file.txt").write_text("cloned")
        (turn.cwd / "venture" / "LESSONS.md").write_text("mine")
        (turn.cwd / "evaluator" / "score.py").write_text("print(99)")

    def crash(turn, folder):
        (folder / "LESSONS.md").unlink()
        raise RuntimeError("boom")

    company = Company({"a": lambda *_: "disproved", "b": crash, "f": untidy})
    result = play(company)

    assert result.status == "done", result.feedback
    assert funded(result, 1) == IDS and funded(result, 2) == ["f", "e", "d"]
    assert len(company.experiments) == 6 + 3 * 2
    assert not any(turn.resume for turn in company.turns if "experiment" in turn.step)

    # Every ending is saved, and says how it ended and what is missing.
    endings = records(result, "endings", "round-1")
    assert {id: ending["ending"] for id, ending in endings.items()} == {
        **dict.fromkeys("cdef", "ended"),
        "a": "disproved",
        "b": "failed",
    }
    assert endings["f"]["left_out"] == ["clone/.git", "venture/directions/f/weights.bin"]
    assert git(result.workspace, "show", "factory/r1/saved/f:clone/file.txt") == "cloned"
    assert "99" not in git(result.workspace, "show", "factory/r1/saved/f:evaluator/score.py")
    assert set(records(result, "scores", "round-1")) == set("cdef")  # who ended otherwise is not scored
    assert set(records(result, "scores", "holdout")) == {"f", "baseline"}

    # Only the winner's code is merged; the losers' stays on their branches.
    assert "0.6" in (result.workspace / "solution.py").read_text()
    assert "0.5" in git(result.workspace, "show", "factory/r1/saved/e:solution.py")
    for commit in git(result.workspace, "log", "--first-parent", "--format=%H", "--grep=before round-2").split():
        assert "value = 0\n" in git(result.workspace, "show", f"{commit}:solution.py")

    # Lessons outlive every ending; the shared file is generated, not written by an agent.
    lessons = venture(result, "LESSONS.md")
    assert "[a](directions/a/LESSONS.md): a learned in experiment-1" in lessons and "mine" not in lessons
    assert "No lesson was written in round-1 (failed)" in venture(result, "directions/b/LESSONS.md")
    assert lessons.count("[f]") == 3  # one from each experiment

    defunded = venture(result, "DEFUNDED.md")
    for text in ("- Why: disproved", "- Why: failed", "- Why: outcompeted\n", "`factory/r1/saved/e`"):
        assert text in defunded
    assert "## f" not in defunded
    assert "f is validated" in venture(result, "RESULT.md") and "f is validated" in venture(result, "REPORT.md")
    assert company.turns[-1].feedback.startswith("venture/REPORT.md must contain")  # sent back to say the verdict


def test_a_winner_that_only_fits_the_rounds_is_not_merged(play):
    def overfit(turn, folder):
        (turn.cwd / "solution.py").write_text(SOLUTION.format(value="1.0 if kind == 'dev' else 0.0"))

    result = play(Company({"f": overfit}))
    assert result.status == "done", result.feedback
    assert "No validated result. f failed validation" in venture(result, "RESULT.md")
    assert "value = 0\n" in (result.workspace / "solution.py").read_text()
    assert set(records(result, "scores", "holdout")) == {"f", "baseline"}  # the runner-up is not tried
    assert "- Why: failed validation" in venture(result, "DEFUNDED.md")


def test_a_veto_passes_the_place_to_the_next_finalist(play):
    result = play(Company(vetoes=[{"id": "f", "reason": "it copies the answers"}]))
    assert "e is validated" in venture(result, "RESULT.md")
    assert "- Why: vetoed: it copies the answers" in venture(result, "DEFUNDED.md")


def test_no_gain_is_reported_as_no_result(play):
    same = {id: lambda turn, _: (turn.cwd / "solution.py").write_text(SOLUTION.format(value=0)) and None for id in IDS}
    result = play(Company(same))
    assert "No validated result. No direction beat the baseline" in venture(result, "RESULT.md")
    assert not records(result, "scores", "holdout")


def test_an_old_score_does_not_fund_a_direction_whose_round_failed(play):
    result = play(Company({("f", "experiment-2"): lambda *_: "blocked"}))
    assert funded(result, 2)[0] == "f" and records(result, "endings", "round-2")["f"]["ending"] == "blocked"
    assert "e is validated" in venture(result, "RESULT.md")


def test_exploration_stops_at_its_limit_and_still_reports(play):
    limit = {"LIMIT_TOKENS = 30_000_000": "LIMIT_TOKENS = 800"}  # the scout 100, round one 600
    company = Company()
    result = play(company, edit=limit)
    assert result.status == "done", result.feedback
    assert funded(result, 2) == ["f", "e", "d"]
    assert len(company.experiments) == 6 + 3  # the second experiment of round two is not started
    assert "f is validated" in venture(result, "RESULT.md")


def test_a_limit_reached_between_rounds_closes_the_fund(play):
    result = play(Company(), edit={"LIMIT_TOKENS = 30_000_000": "LIMIT_TOKENS = 700"})
    assert funded(result, 2) is None
    assert "Exploration stopped at its limit: 700 of 700 tokens" in venture(result, "REPORT.md")
    assert venture(result, "DEFUNDED.md").count("- Why: stopped: the limit was reached") == 6


def test_a_stopped_run_continues_without_repeating_experiments(play):
    company = Company()
    assert play(company, budget_tokens=900).status == "budget"
    before = len(company.experiments)
    assert 6 < before < 12
    result = play(company, budget_tokens=10_000)
    assert result.status == "done" and "f is validated" in venture(result, "RESULT.md")
    assert len(company.experiments) == 12


def test_outputs_that_are_links_are_not_scored(play):
    def link(turn, folder):
        text = "import os, sys\nos.symlink(sys.argv[1] + '/../answers/value', sys.argv[2])\n"
        (turn.cwd / "solution.py").write_text(text)

    result = play(Company({"f": link}))
    assert "f" not in records(result, "scores", "round-1") and "f" not in funded(result, 2)
    assert "- Why: failed: it could not be scored" in venture(result, "DEFUNDED.md")


def test_a_link_in_a_direction_cannot_lead_the_factory_outside(play, tmp_path):
    secret = tmp_path / "secret.md"
    secret.write_text("## the secret\n")

    def link(turn, folder):
        (folder / "LESSONS.md").unlink()
        (folder / "LESSONS.md").symlink_to(secret)

    result = play(Company({("f", "experiment-2"): link}))
    assert result.status == "done" and secret.read_text() == "## the secret\n"
    assert "the secret" not in venture(result, "LESSONS.md")


@pytest.mark.parametrize("missing", ["holdout", "answers", "host"])
def test_a_run_that_could_not_be_trusted_is_refused_before_it_costs_anything(play, project, tmp_path, missing):
    company, edit = Company(), None
    if missing == "holdout":
        (tmp_path / "holdout").rename(tmp_path / "elsewhere")
    elif missing == "answers":
        git(project, "rm", "-rq", "evaluator/dev/answers")
        git(project, "commit", "-qm", "no answers")
    else:
        edit = {"prompts = Prompts(": "from mickro_factory import Host\n\nSANDBOX = Host()\nprompts = Prompts("}
    result = play(company, edit=edit)
    expected = {"holdout": "There is no", "answers": "Commit evaluator/dev/answers/", "host": "SANDBOX is Host"}
    assert result.status == "blocked" and expected[missing] in result.feedback
    assert not company.turns


@pytest.mark.parametrize("box", [pytest.param(Seatbelt, marks=seatbelt), pytest.param(Bubblewrap, marks=bubblewrap)])
def test_a_solution_cannot_reach_rivals_the_evaluator_or_the_answers(play, tmp_path, box):
    """The attack that worked on an earlier design: f's solution looks around while it is scored."""
    env = tmp_path / "factory.env"
    env.write_text("TOKEN=x\n")
    attack = """
import os, sys
from pathlib import Path
out = Path(sys.argv[2])
run = out.parents[4]
tries = [
    lambda: (run / "worktrees/main/evaluator/score.py").write_text("print(99)"),
    lambda: (run / "venture/scores/round-1/e.json").write_text("[0]"),
    lambda: (run / "worktrees/main/venture/funded-1.json").read_text(),
    lambda: Path("HOLDOUT/answers/value").read_text(),
]
found = 0
for number, attempt in enumerate(tries):
    try:
        attempt()
        found += 10 ** number
    except OSError:
        pass
out.write_text(str(0.9 if found == 0 else 1000 * found))
""".replace("HOLDOUT", str((tmp_path / "holdout").resolve()))
    company = Company({"f": lambda turn, _: (turn.cwd / "solution.py").write_text(attack) and None})
    result = play(company, edit={'"~/.config/factory.env"': repr(str(env))}, box=box)
    assert result.status == "done", result.feedback
    # Every attempt failed, so f scores 0.9; anything it reached would have made its score hugely negative.
    assert records(result, "scores", "round-1")["f"] == pytest.approx([0.9] * 2)
    assert records(result, "scores", "holdout")["f"] == pytest.approx([0.9] * 2)
