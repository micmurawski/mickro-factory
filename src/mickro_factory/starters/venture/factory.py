"""R&D within a budget: fund many small bets, then more effort for those that show evidence. See README.md.

fac run factory/factory.py --id faster --budget 70
"""

import os
import sys
from pathlib import Path

from portfolio import BASELINE, HOLDOUT, Direction, Evaluation, Portfolio, Veto, code, save, start

from mickro_factory import (
    Bubblewrap,
    Check,
    Flow,
    Human,
    JsonFile,
    Merge,
    Prompts,
    PromptTemplate,
    Seatbelt,
    Step,
    TaskFile,
    agent,
    each,
)

# Your project ----------------------------------------------------------------------------
# RUN runs a solution, from the root of the project: it reads $INPUTS and writes $OUTPUT, using $SEED.
# SCORE runs in the evaluator's folder: it compares $OUTPUT with $ANSWERS and prints one number.
RUN = 'python3 solution.py "$INPUTS" "$OUTPUT" "$SEED"'
SCORE = 'python3 score.py "$OUTPUT" "$ANSWERS"'
EVALUATOR = "evaluator"  # committed: your scoring code, and dev/inputs and dev/answers for the rounds
HOLDOUT_DATA = Path(os.environ.get("MF_HOLDOUT", "~/venture-holdout")).expanduser().resolve()  # inputs/ and answers/
HIGHER_IS_BETTER = True
MIN_MARGIN = 0.0  # the smallest gain worth having; the margin grows with the baseline's own noise
SEEDS = (1, 2, 3, 4, 5)
TIMEOUT = 900  # seconds, for all seeds of one direction

# Your fund -------------------------------------------------------------------------------
WIDTH = (6, 3)  # directions in each round
DEPTH = (1, 2)  # experiments each of them gets in that round
LIMIT_USD = 50.0  # exploration stops here and the report is written; keep it below fac run --budget
LIMIT_TOKENS = 30_000_000  # the same, for harnesses that do not report dollars
CONCURRENCY = 3
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode

# Agents and solutions run in a sandbox, or they could read the holdout. The token file is described in README.md.
PLUGIN = Path(__file__).resolve().parent / "plugin"
SANDBOX = (Seatbelt if sys.platform == "darwin" else Bubblewrap)(
    env_file=os.environ.get("MF_ENV_FILE", "~/.config/factory.env"),
    hide=["~", os.environ.get("MICKRO_FACTORY_HOME") or "~/.mickro-factory", HOLDOUT_DATA],
    read_only=[PLUGIN],
)
# ------------------------------------------------------------------------------------------

prompts = Prompts("prompts")
READS = ["Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)"]
WEB = ["WebSearch", "WebFetch"]


def worker(skill: str | None = None, *, runs: list[str] = READS):
    """An agent with one skill: the recipe's own, and only that one."""
    return agent(skill, harness=HARNESS, plugin=PLUGIN, allowed=runs)


evaluation = Evaluation(
    run=RUN,
    score=SCORE,
    evaluator=EVALUATOR,
    holdout=HOLDOUT_DATA,
    seeds=SEEDS,
    timeout=TIMEOUT,
    higher_is_better=HIGHER_IS_BETTER,
    min_margin=MIN_MARGIN,
    sandbox=SANDBOX,
    concurrency=CONCURRENCY,
)
fund = Portfolio(evaluation, width=WIDTH, limit_usd=LIMIT_USD, limit_tokens=LIMIT_TOKENS)
founder = worker("experimenting", runs=[*READS, *WEB, "Bash"])  # any command: the sandbox is what bounds it
critic = worker("auditing")  # one from another model family shares fewer blind spots


def round_of(number: int):
    """Fund directions, let each run its experiments and save its work, collect the lessons, score."""
    stage = f"round-{number}"
    ends = {ending: save(stage, ending, EVALUATOR) for ending in ("ended", "disproved", "blocked", "failed")}
    line, edges = Check("start", start, inputs=["task"]), []
    for turn in range(1, DEPTH[number - 1] + 1):
        Experiment = Step(
            f"experiment-{turn}",
            founder,
            PromptTemplate(prompts.experiment).fill(
                number=turn, of=DEPTH[number - 1], round=number, run=RUN, score=SCORE, evaluator=EVALUATOR
            ),
            inputs=["thesis", "task"],
            routes=["disproved"],
        )
        if turn > 1:
            Affordable = Check(f"affordable-{turn}", fund.affordable)
            line = line >> Affordable
            edges.append(Affordable - "revise" >> ends["ended"])
        line = line >> Experiment
        edges += [Experiment - ending >> ends[ending] for ending in ("disproved", "blocked", "failed")]
    body = Flow(line >> ends["ended"], *edges, name="direction")
    Explored = each(body, over=f"funded-{number}", name=stage, concurrency=CONCURRENCY, model=Direction)
    return fund.fund(number), Explored, fund.collect(number), evaluation.each(stage, f"scored-{number}")


# The steps -------------------------------------------------------------------------------
Ready = code("ready", fund.ready, outputs={"baseline": TaskFile("venture/baseline.json")})
Measure = code("measure", fund.measure, outputs={"margin": "venture/BASELINE.md"})
Thesis = Step(
    "thesis",
    worker(),
    PromptTemplate(prompts.thesis).fill(evaluator=EVALUATOR),
    inputs=["margin"],
    outputs={"thesis": "venture/THESIS.md"},
    interactive=True,
)
Scout = Step(
    "scout",
    worker(runs=READS + WEB),
    PromptTemplate(prompts.scout).fill(width=WIDTH[0], evaluator=EVALUATOR),
    inputs=["thesis", "margin"],
    outputs={"directions": TaskFile("venture/directions.json", Direction)},
)
Finalists = code(
    "finalists",
    fund.finalists,
    inputs=[f"funded-{len(WIDTH)}"],
    outputs={"finalists": TaskFile("venture/finalists.json", Direction)},
    routes=["close"],
)
Critic = Step(
    "critic",
    critic,
    PromptTemplate(prompts.critic).fill(evaluator=EVALUATOR, run=RUN),
    inputs=["thesis", "finalists"],
    outputs={"vetoes": JsonFile("venture/vetoes.json", list[Veto])},
    session="fresh",
)
Pick = code(
    "pick",
    fund.pick,
    inputs=["finalists", "vetoes"],
    outputs={"winner": TaskFile("venture/winner.json"), "validation": TaskFile("venture/validation.json")},
    routes=["close"],
)
Validated = evaluation.each(HOLDOUT, "validation")
Decide = code("decide", fund.decide, inputs=["winner"], routes=["refuted"])
Landed = each(Check("start", start, inputs=["task"]) >> Merge(), over="winner", name="land")
Account = code("account", fund.account, outputs={"result": "venture/RESULT.md"})
Report = Step("report", worker(), prompts.report, inputs=["thesis", "result"], outputs={"report": "venture/REPORT.md"})

# The line --------------------------------------------------------------------------------
Agreed = Thesis * Human("approve-thesis", "Is this the goal, and is the margin right? Next you see the report.")
Scouted = (Scout * Check("proposed", fund.proposed, inputs=["directions"])).limit(3)
Reported = (Report * Check("honest", fund.honest)).limit(3) * Human("approve-report", "Read venture/REPORT.md.")

rounds = [round_of(number) for number in range(1, len(WIDTH) + 1)]
line, routes = Ready >> evaluation.each(BASELINE, "baseline") >> Measure >> Agreed >> Scouted, []
for (Fund, Explored, Collect, Scored), Next in zip(rounds, [*(r[0] for r in rounds[1:]), Finalists], strict=True):
    line = line >> Fund >> Explored >> Collect >> Scored
    # A direction that failed is not the end of the round; a round with nobody left is the end of exploration.
    routes += [Explored - "incomplete" >> Collect, Scored - "incomplete" >> Next]
    routes += [Fund - "close" >> Account, Collect - "close" >> Account]

factory = Flow(
    line >> Finalists >> Critic >> Pick >> Validated >> Decide >> Landed >> Account >> Reported,
    *routes,
    Finalists - "close" >> Account,
    Pick - "close" >> Account,
    Validated - "incomplete" >> Decide,
    Decide - "refuted" >> Account,
    Landed - "incomplete" >> Account,
    name="venture",
    sandbox=SANDBOX,
)
