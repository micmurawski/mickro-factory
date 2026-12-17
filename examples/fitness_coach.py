"""Talk with Claude about your fitness goals in a terminal window, then get a plan.

python examples/fitness_coach.py
python examples/fitness_coach.py --env-file ~/.config/factory.env    # in Docker
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from mickro_factory import Claude, Docker, Flow, Step

Gather = Step(
    "gather",
    Claude(),
    """Interview me about my fitness goals. Do not make a plan yet; another agent does that later.
Ask one short question at a time and follow up on vague answers. Cover: the goal and why it matters,
timeline, current activity and experience, injuries or health conditions, days and minutes available,
equipment, and what I enjoy or dislike. I may skip any question.
When you have enough, summarise it, let me correct it, and write the file.""",
    outputs={"goals": "goals.md"},
    interactive=True,
)
Plan = Step(
    "plan",
    Claude(),
    """Write a realistic weekly fitness plan from these goals. Respect every constraint, explain the
progression over the first four weeks, and list what is still unknown. Do not diagnose; say where a
doctor or physiotherapist should be asked first.""",
    inputs=["goals"],
    outputs={"plan": "plan.md"},
)
coach = Flow(Gather >> Plan, name="fitness-coach")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=Path("~/.mickro-factory/fitness"))
    parser.add_argument("--run-id", help="resume an earlier run")
    parser.add_argument("--env-file", type=Path, help="Claude token file; runs both agents in Docker")
    args = parser.parse_args()
    workspace = args.workspace.expanduser()
    workspace.mkdir(parents=True, exist_ok=True)
    template = Path(__file__).parent.parent / "docker" / "home"
    box = Docker("mickro-factory", env_file=args.env_file, home=template) if args.env_file else None
    result = asyncio.run(coach.run(workspace=workspace, isolate=False, run_id=args.run_id, sandbox=box, budget_usd=2))
    print(f"{result.status} {result.feedback}\nrun {result.run_id}, ${result.cost_usd:.2f}")
    for name, artifact in result.artifacts.items():
        print(f"{name}: {artifact.source}")
