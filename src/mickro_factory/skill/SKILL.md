---
name: mickro-factory
description: Install the mickro-factory CLI (`fac`) and author recipes, the Python files that wire AI agents, checks and people into a software factory, starting from a bundled starter: SDLC, SDLC with GitHub review in the loop, one pull request per task, deep research, or R&D within a budget. Use when someone wants to install mickro-factory or fac, set up a software factory or agent pipeline for a project, have a team review and approve agents' work in GitHub pull requests, build a deep-research pipeline (fan-out explorers with an adversarial critic), improve a measurable solution by funding competing R&D directions, write or change a recipe or factory.py, wire Step, Check, Human, Merge or each into a Flow, or run, resume and watch a factory.
metadata:
  version: 0.3.12
---

# mickro-factory

mickro-factory turns a Python expression into a software factory: agents do the work, checks judge it,
people approve it, and work that isn't good enough goes back. A **recipe** is a Python file that defines
one `Flow`; `fac` runs it.

This skill matches mickro-factory 0.3.12 (see `version` above). If `fac --version` reports another
version, run `fac skill install` to update every installed copy of the skill. `--harness claude`, `codex` or
`antigravity` installs it for that tool.

## Install the CLI

Needs Python 3.11+, git, macOS or Linux, and Claude Code (`claude`) for `Claude` agents.

```sh
pipx install mickro-factory            # recommended: `fac` on PATH, isolated
pip install mickro-factory             # or into the current environment
pipx install 'mickro-factory[tui]'     # with the `fac top` viewer
pipx install -e /path/to/clone         # from a checkout, editable
fac --version
```

Before the first run, trust the factory's folder once, so agents never stop at Claude's trust prompt:
`mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude`, choose "Yes", then `/exit`.

Agents run on the host with the host's `claude` login by default. Docker needs a token
(`claude setup-token`) in an env file: `Docker("mickro-factory", env_file="~/.config/factory.env")`.

## Author a recipe

You write the recipe for the person; they review it and run it. Work in this order.

**1. Find out what the factory is for.** Read the project (README, build files, CI config) and ask only
what you can't find out:

- the commands that judge work: tests, lint, type checks (`pytest -q`, `npm test`, `ruff check .`);
- where work starts (a conversation with them, an issue, an existing spec) and what should come out
  (merged code, a pull request, a release);
- where a person must approve, and where agents may go on alone;
- how deployment and monitoring work here, if the factory should reach them;
- the budget, which agents to use (`Claude`, `Codex`, `Antigravity`, `OpenCode`), and whether to sandbox them.

**2. Start from the SDLC starter.** It is a complete, reviewed line from an interview to merged code, and
most factories are a cut-down or extended version of it:

```sh
fac new factory          # copies the starter into ./factory (another folder: fac new path/to/it)
```

```text
factory/
  factory.py   the steps and the line, about 85 lines; settings at the top
  prompts/     one Markdown prompt per step: prompts/spec-review.md is prompts.spec_review
  plugin/      the skills its agents use (tdd, code-review, ...), loaded with --plugin-dir
  README.md    what each stage does, and credits
```

Its line, in `factory.py`:

```python
Specified = (Spec * SpecReview).limit(3) * Human("approve-spec", ...)
Planned = (Plan * PlanReview).limit(3) * Human("approve-plan", ...)
Built = each(
    (Code * Tests * Lint * TaskReview).limit(5) * Merge(verify=...), over="tasks", concurrency=3, model=SliceTask
)
Hardened = (Harden * Tests * Lint * BranchReview).limit(3)
Proposed = PullRequest * Human("approve-merge", ...)
Released = ReleasePlan * Human("approve-release", ...)

factory = Flow(
    Interview >> Specified >> Planned >> Built >> Hardened >> Proposed >> Released >> Deploy >> Monitor,
    Built - "incomplete" >> Human("help", ...),
    name="sdlc",
)
```

**3. Make it theirs.** Change only what the answers call for, and keep the rest:

- Set `TESTS`, `LINT` and `COMMANDS` (what builders may run) in the section marked `Your environment`.
- Set `HARNESS` there too, when the person wants another tool to run the agents: `claude`, `codex`,
  `antigravity` or `opencode`. Claude Code reads the skills from the plugin; the others get the
  skill's text in the agent's prompt.
- Replace the `Deploy` and `Monitor` placeholders (`Pass`) with a `Step`, a `Check` or a nested `Flow`,
  or leave them as placeholders and say so.
- Drop stages that aren't wanted by removing them from the line, and their steps, prompts and unused
  skills. If a dropped stage wrote an artifact that a later step reads (`requirements`, `spec`), either
  make it a run input (`inputs=[...]`, given with `--input`) or change the later step.
- Prefer asking to run inputs. When a person is there at the start, the first step is interactive
  and asks what to build, like the starter's `interview`; use `--input` only for what a machine
  already has, such as an issue number or a spec file.
- Change what an agent is told by editing its file in `prompts/`, not the Python.
- Add a check by adding a `Check` to the loops where work is judged, and to `Merge(verify=...)`.
- Rename `name="sdlc"` to what the factory makes.

**A team that reviews on GitHub.** When people other than the one at the terminal should comment on and
approve the work, start from one of these instead:

```sh
fac new factory --starter sdlc-github-review   # the SDLC line; spec, plan, each task, hardening and release are PRs
fac new factory --starter pull-requests        # smaller: a plan, then one PR per task
```

Both wrap work in `land(work, "stage")` from their `pull_requests.py`: it opens the pull request, waits for
comments, sends them (and pushed commits, failed checks, conflicts) to the agent that starts `work`, posts its
answers, and merges once the latest commit is approved. Waiting calls no models.

- Set `BASE`, `MERGE`, `REVIEWERS`, `WAIT` and `TRUSTED` at the top of `pull_requests.py`; set the test
  commands in `factory.py`, or in `sdlc/factory.py` for `sdlc-github-review`.
- To put another stage through a pull request, wrap it in `land(...)`. One step in it needs
  `outputs={"proposal": PROPOSAL}` and `PROPOSE` in its prompt.
- Tell the person: `gh auth login` and a remote named `origin` are needed; `fac run` must keep running to react
  to comments; and GitHub does not let them approve pull requests opened by their own account, so they
  comment `/approve`, or log `gh` in with a separate account.
- Don't give agents `gh` or `git push`: the recipe pushes, answers and merges.

**Research instead of code.** When the factory should answer a question rather than change code
(market, literature or technology research, due diligence), start from the research starter:

```sh
fac new factory --starter research
```

```python
LAYERS = 3          # rounds of fan-out; the director may stop earlier with the route "enough"
WIDTH = (5, 4, 3)   # most questions per layer: wide first, then only the gaps the critic found
SOURCES = 3         # distinct URLs each explorer's notes must cite (a Python Check)

# per layer: Direct (writes research/layer-N/questions.md) >> each question: (Explore * Sourced) * Merge
#            >> Challenge (a fresh critic re-opens sources, writes research/layer-N/CHALLENGE.md)
factory = Flow(Scope >> layer 1 >> ... >> layer N >> (Report * Cited * Audit).limit(3) * Human("approve-report"),
               *(Direct - "enough" >> Reported for later layers))
```

Adapt it the same way: the settings at the top, prompts in `prompts/`, and `critic`, which may be
another harness that can search the web. Keep the critic a verifier with its own fresh conversation
(`session="fresh"`): it must open sources and give verdicts with URLs, not argue with the explorers.
Every agent gets `WebSearch` and `WebFetch`; none needs `Bash`.

**R&D on something measurable.** When several approaches should compete to beat a baseline, and a command
can score them, start from the venture starter:

```sh
fac new factory --starter venture
```

It funds directions in rounds by measured score (`WIDTH`, `DEPTH`), keeps every direction's work on
`factory/<run-id>/saved/<id>`, and merges only a winner that also beats the baseline on a holdout. Before the
first run the person needs a committed `evaluator/` with `dev/inputs` and `dev/answers`, a holdout outside the
repository, and a token file for the sandbox: its README has the contract. Set `RUN`, `SCORE` and `MIN_MARGIN`
to fit. Ask for a trusted metric first; without one, don't use this starter. Never put the holdout in the
repository, read it, or replace the sandbox with `Host`.

For a very small factory (one or two steps), skip the starter and write it directly:

```python
"""What this factory makes."""

from mickro_factory import Check, Claude, Flow, Human, Merge, Step, TaskFile, each

TESTS = "pytest -q"  # environment-specific settings at the top

Plan = Step(
    "plan",
    Claude(),
    "Ask me what to build, then split it into small tasks with testable acceptance criteria.",
    outputs={"tasks": TaskFile("tasks.md")},
    interactive=True,
)
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Implement the task, test first.", inputs=["task"])
Review = Step("review", Claude(), "Review the change strictly against the task.", inputs=["task"])
Build = (Code * Check("tests", TESTS) * Review).limit(5)
Tasks = each(Build * Merge(verify=TESTS), over="tasks", concurrency=3)

factory = Flow(
    Plan * Human("approve-plan") >> Tasks,
    Tasks - "incomplete" >> Human("help"),
    name="build",
)
```

**4. Check it** with `fac check` (below) until it passes, then hand it over: say what each stage does,
what you changed from the starter, and the command to run it with a budget. Don't start a run
yourself unless asked: runs call agents and cost money.

### Building blocks

| Write | Meaning |
| --- | --- |
| `Step(name, harness, prompt, inputs=[...], outputs={...})` | an agent does a job |
| `Check(name, "command")` or `Check(name, fn)` | judges the work; `fn(check)` returns a list of problems, empty means pass |
| `Human(name, "instructions")` | a person approves, asks for changes or stops |
| `A >> B` | when A is done, do B |
| `A * B` | A works, B reviews; repeat until B is done (`.limit(n)` rounds, default 5) |
| `A - "outcome" >> B` | when A ends with another outcome, do B |
| `each(body, over="tasks", concurrency=n)` | body runs for every task, each in its own git worktree, in dependency order |
| `Merge(verify="cmd")` | used as the reviewer of a task: merge it into the result, one at a time |
| `Pass(name, "note")` | a placeholder that is done at once, for parts that depend on the environment |
| `Flow(*expressions, name=)` | the whole factory, validated before anything runs |

### Rules that catch most mistakes

- **Names are unique** within a flow. To use one definition twice, `.named("other")` it.
- **Files pass between steps as artifacts.** `outputs={"spec": "SPEC.md"}` names a file a step must
  write; a later step reads it with `inputs=["spec"]`. Run inputs (`--input issue=42`) are artifacts too.
  Inside `each`, the body gets the task as the input `"task"`.
- **Task lists** come from `TaskFile("tasks")` (a folder with a `task-<id>.md` per task and a generated,
  sorted `tasks.md`), `TaskFile("tasks.md")` (one Markdown file) or `TaskFile("tasks.json")`. Each task
  has `id`, an optional `title`, `goal`, `acceptance` and `depends_on`. Agents are asked to report their
  progress on a task; don't add that to prompts. Add fields by subclassing `Task` and passing `model=`
  to both `TaskFile(...)` and `each(...)`.
- **Outcomes.** Every unit can end `done`. Reviewers can also answer `revise`. Agents can answer
  `blocked`, or any name listed in `routes=[...]`. `each` ends `incomplete` when a task fails. An outcome
  with no `-` route ends the run with that outcome.
- **Permissions.** `Claude()` may edit files; every command it may run goes in `allowed_tools`, such as
  `["Bash(pytest *)"]`. Skills: `Claude(plugins=["path/to/plugin"], skills=["plugin:skill"],
  allowed_tools=["Skill"])`. Give each agent one skill, the one its job needs, and keep the others
  away with `disallowed_tools=["Skill(other)"]`: an agent told about four skills uses none of them
  well. `fac run --permissions auto` lets the agent's automatic review decide about
  the rest; suggest `--permissions unsafe` only with a sandbox.
- **Harnesses.** `Claude`, `Codex`, `Antigravity` and `OpenCode` are built in. `agent("tdd", plugin=..., allowed=[...])`
  builds the same agent for whichever harness the recipe names, so the recipe can be run by another tool
  without rewriting it; `MF_HARNESS` names it for the whole run.
- **Expressions do nothing on their own.** Only what is passed to `Flow(...)` runs. Define exactly one
  flow per file, or run a specific one with `fac run recipe.py:name`.
- **Prompts are plain strings.** Keep long ones as Markdown files in a `prompts/` folder beside the
  recipe: `prompts = Prompts("prompts")`, then `prompts.spec_review` is `prompts/spec-review.md`.
  Use `PromptTemplate("... {name} ...").fill(name=...)` for one prompt with variations.
- **Interactive steps** (`interactive=True`) are a conversation with a person in a terminal window.

## Check before you run

Always check a recipe before running it; checking is free and starts no agents:

```sh
fac check factory/factory.py   # validates wiring, inputs and artifacts; prints the graph
```

To try the wiring without agents or cost, replace harnesses with `Scripted(fn)`, where `fn(turn)` edits
files in `turn.cwd` and returns `Reply("done", summary="...")`, and run
`asyncio.run(factory.run(isolate=False))` in a scratch folder.

## Run it

```sh
fac run factory/factory.py --id shop --budget 20
fac list runs                    # what ran, and how it ended
fac top --id shop                # browse tasks and progress (needs the [tui] extra)
fac watch --id shop code         # follow one agent
fac chat --id shop code          # open an agent's conversation, when it is not working
fac inbox / fac review           # what waits for a person, and answer it
fac stop --id shop               # stop a run from another terminal
fac resume                       # continue a stopped run
fac retry --id shop tasks        # on resume, run again the tasks that did not finish
```

Work happens on the branch `factory/<run-id>/main`; the checkout is never touched. Runs, prompts and
agent output are kept in `~/.mickro-factory/runs/<run-id>`.
