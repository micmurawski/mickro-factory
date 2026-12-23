"""Deep research: layers of parallel exploration, each challenged by an adversarial critic. See README.md.

fac run factory/factory.py --id market --budget 15
"""

import os
import re
from pathlib import Path

from mickro_factory import Check, Flow, Human, Merge, Prompts, PromptTemplate, Step, Task, TaskFile, agent, each

# Your research ---------------------------------------------------------------------------
LAYERS = 3  # at most this many rounds of fan-out; the director stops earlier when the brief is answered
WIDTH = (5, 4, 3)  # at most this many questions in layer 1, 2, 3...: wide first, then narrow on the gaps
SOURCES = 3  # each explorer's notes must cite at least this many distinct sources
CONCURRENCY = 4  # explorers at once
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode
# ------------------------------------------------------------------------------------------

prompts = Prompts("prompts")
PLUGIN = Path(__file__).resolve().parent / "plugin"
READS = ["Read", "Grep", "Glob"]
WEB = ["WebSearch", "WebFetch"]


def worker(skill: str | None = None, *, runs: list[str] = READS + WEB):
    """An agent with one skill: the recipe's own, and only that one.

    Every agent may read the workspace and the web. The harness is HARNESS: Claude Code reads
    the skill from the plugin, the others get its text in the prompt.
    """
    return agent(skill, harness=HARNESS, plugin=PLUGIN, allowed=runs)


class Question(Task):
    angle: str = ""  # the perspective it is asked from: a different angle finds different sources


director = worker("sourcing")
explorer = worker("sourcing")
# The critic works in a fresh conversation and never sees how an explorer reasoned, only what it wrote.
# A critic from another model family shares fewer blind spots: any harness that can search the web works.
critic = worker("challenging")


def section(text: str, name: str) -> str:
    """The text under '## name', up to the next '## ' heading."""
    return re.split(r"^## ", text.partition(f"## {name}")[2], maxsplit=1, flags=re.MULTILINE)[0]


def citations(text: str) -> set[int]:
    """The source numbers cited as [1], [1, 3] or [2-4]. A bracketed year such as [2025] is not one."""
    numbers: set[int] = set()
    for group in re.findall(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", text):
        for part in group.split(","):
            first, last = (int(bound) for bound in (re.split(r"[-–]", part) * 2)[:2])
            if last < 1000:
                numbers.update(range(first, last + 1))
    return numbers


def sourced(layer: int):
    """An explorer's notes exist, have their sections, and cite enough distinct sources."""

    def test(check) -> list[str]:
        path = check.workspace / "research" / f"layer-{layer}" / f"{check.artifacts['task']['id']}.md"
        if not path.is_file():
            return [f"Write your notes to {path.relative_to(check.workspace)}"]
        text = path.read_text(encoding="utf-8")
        problems = [
            f"The notes need a '## {name}' section" for name in ("Claims", "Sources") if f"## {name}" not in text
        ]
        urls = set(re.findall(r"https?://[^\s)>\]]+", section(text, "Sources")))
        if len(urls) < SOURCES:
            problems.append(f"'## Sources' lists {len(urls)} distinct URLs; find at least {SOURCES}")
        return problems

    return test


def cited(check) -> list[str]:
    """Every source REPORT.md cites, as [n], [n, m] or [n-m], is a numbered entry with a URL under '## Sources'."""
    path = check.workspace / "REPORT.md"
    if not path.is_file():
        return ["Write REPORT.md"]
    body, _, sources = path.read_text(encoding="utf-8").partition("## Sources")
    listed = {int(n) for n, line in re.findall(r"^\s*(\d+)\.\s+(.*)$", sources, re.MULTILINE) if "http" in line}
    used = citations(body)
    problems = [] if used else ["The report cites nothing: mark claims with [n]"]
    problems += [f"[{n}] is cited but not listed with a URL under '## Sources'" for n in sorted(used - listed)]
    return problems


def layer(number: int, width: int):
    """Plan questions, explore them in parallel, then challenge what was found."""
    known = ["brief"] if number == 1 else ["brief", f"critique-{number - 1}"]
    Direct = Step(
        f"direct-{number}",
        director,
        PromptTemplate(prompts.direct).fill(layer=number, layers=LAYERS, width=width),
        inputs=known,
        outputs={f"questions-{number}": TaskFile(f"research/layer-{number}/questions.md", Question)},
        routes=[] if number == 1 else ["enough"],
    )
    Explore = Step(
        f"explore-{number}", explorer, PromptTemplate(prompts.explore).fill(layer=number), inputs=["brief", "task"]
    )
    Sourced = Check(f"sourced-{number}", sourced(number), inputs=["task"])
    Explored = each(
        (Explore * Sourced).limit(3) * Merge(f"merge-{number}"),
        over=f"questions-{number}",
        concurrency=CONCURRENCY,
        model=Question,
    )
    Challenge = Step(
        f"challenge-{number}",
        critic,
        PromptTemplate(prompts.challenge).fill(layer=number),
        inputs=["brief", f"questions-{number}"],
        outputs={f"critique-{number}": f"research/layer-{number}/CHALLENGE.md"},
        session="fresh",
    )
    return Direct, Explored, Challenge


# The steps -------------------------------------------------------------------------------
Scope = Step("scope", worker("sourcing"), prompts.scope, outputs={"brief": "research/BRIEF.md"}, interactive=True)
Report = Step("report", director, prompts.report, inputs=["brief"], outputs={"report": "REPORT.md"})
Cited = Check("cited", cited)
Audit = Step("audit", critic, prompts.audit, inputs=["brief"], session="fresh")

# The line --------------------------------------------------------------------------------
Reported = (Report * Cited * Audit).limit(3) * Human("approve-report", "Read REPORT.md. Ask for changes or approve.")

layers = [layer(number, WIDTH[min(number, len(WIDTH)) - 1]) for number in range(1, LAYERS + 1)]
line = Scope
for Direct, Explored, Challenge in layers:
    line = line >> Direct >> Explored >> Challenge

factory = Flow(
    line >> Reported,
    *(Explored - "incomplete" >> Challenge for _, Explored, Challenge in layers),  # challenge what was found
    *(Direct - "enough" >> Reported for Direct, _, _ in layers[1:]),
    name="research",
)
