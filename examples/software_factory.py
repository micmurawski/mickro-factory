"""A whole software factory, offline: scripted agents, real git, checks and scheduling.

python examples/software_factory.py            # approvals are answered automatically
python examples/software_factory.py --human    # approve in a terminal window
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import tempfile
from pathlib import Path

from mickro_factory import Check, Flow, Human, Merge, Reply, Scripted, Step, TaskFile, Turn, each
from mickro_factory.review import pending


def gather(turn: Turn) -> Reply:
    text = f"# Requirements\n\n{turn.inputs['idea']}\n"
    if turn.feedback:
        text += f"\nChanged after review: {turn.feedback}\n"
    (turn.cwd / "requirements.md").write_text(text)
    return Reply("done", summary="Wrote the requirements.")


def plan(turn: Turn) -> Reply:
    # The first plan has a cycle. TaskFile rejects it and the planner gets a repair turn.
    first_needs = [] if turn.feedback else ["main"]
    tasks = [("add", first_needs), ("subtract", first_needs), ("main", ["add", "subtract"])]
    data = [{"id": id, "goal": f"Write {id}", "acceptance": ["tests pass"], "depends_on": d} for id, d in tasks]
    (turn.cwd / "tasks.json").write_text(json.dumps(data, indent=2))
    return Reply("done", summary="Split the work into three tasks.")


def execute(turn: Turn) -> Reply:
    name = turn.inputs["task"]["id"]
    if name == "main":
        source = "from add import add\nfrom subtract import subtract\n\nprint(add(2, 3), subtract(2, 3))\n"
    else:
        sign = "+" if name == "add" else "-"
        # The first attempt does not compile, so the check sends it back.
        source = f"def {name}(a, b):\n    return a {sign} b\n" if turn.feedback else f"def {name}(a, b)\n"
    (turn.cwd / f"{name}.py").write_text(source)
    return Reply("done", summary=f"Implemented {name}.")


def review(turn: Turn) -> Reply:
    return Reply("done", summary="Looks good.")


def paced(agent) -> Scripted:
    """Agents that take a moment, so there is something to watch."""

    async def work(turn: Turn) -> Reply:
        await asyncio.sleep(1.5)
        return agent(turn)

    return Scripted(work)


Gather = Step("gather", paced(gather), "Collect requirements.", ["idea"], {"requirements": "requirements.md"})
Plan = Step("plan", paced(plan), "Split into tasks.", ["requirements"], {"tasks": TaskFile("tasks.json")})
Execute = Step("execute", paced(execute), "Implement the task.", ["task"])
Compiles = Check(
    "compiles", "for f in *.py; do python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' $f || exit 1; done"
)
Review = Step("review", paced(review), "Review the change.", ["task"])
Approve = Human("approve", "Are these requirements right?")
ApprovePlan = Human("approve-plan", "Is this the right split?")

Build = (Execute * Compiles * Review).limit(5).named("build")
Tasks = each(Build * Merge(), over="tasks", concurrency=2)

factory = Flow(
    Gather * Approve >> Plan * ApprovePlan >> Tasks >> Check("works", "python3 main.py"),
    Tasks - "incomplete" >> Human("escalate", "Some tasks did not finish."),
    name="software-factory",
)


class AutoApprove:
    """A stand-in terminal whose person approves everything."""

    def open(self, command, *, cwd, title):
        home, run_id, path = Path(command[-5]), command[-2], command[-1]
        for ticket in pending(home, run_id):
            if ticket.request.path == path:
                ticket.decide("done")


def demo_repository(path: Path) -> Path:
    path.mkdir(parents=True)
    git = ["git", "-C", str(path), "-c", "user.name=demo", "-c", "user.email=demo@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "start"], check=True)
    return path


def main(human: bool) -> None:
    root = Path(tempfile.mkdtemp(prefix="factory-demo-"))
    run = factory.run(
        {"idea": "A tiny calculator"},
        workspace=demo_repository(root / "repo"),
        home=root / "home",
        terminal=None if human else AutoApprove(),
    )
    result = asyncio.run(run)
    print(factory.to_mermaid())
    print(f"{result.status} on branch {result.branch} {result.feedback}")
    subprocess.run(["git", "-C", str(result.workspace), "--no-pager", "log", "--oneline", "--graph"], check=True)
    print(f"Journal: {result.directory / 'journal.jsonl'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--human", action="store_true", help="open a terminal window for each approval")
    main(parser.parse_args().human)
