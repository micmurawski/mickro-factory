# mickro-factory

**Build a software factory out of AI agents, in a few lines of Python.**

A software factory is an assembly line for code. An idea goes in, and tested, reviewed, merged code
comes out. Along the way:

- **agents** do the work: gather requirements, plan, write code, review it;
- **checks** such as tests and linters decide whether the work is good enough;
- **you** approve at the points that matter;
- work that isn't good enough **goes back** until it is.

mickro-factory lets you write that line as one expression:

```python
factory = Flow(Plan >> each(Code * Check("tests", "pytest -q") * Merge(), over="tasks"))
```

"Plan, then for each task: code until the tests pass, then merge."

**Documentation:** [docs/index.md](docs/index.md) has a tutorial, guides and a full reference.

```sh
pipx install mickro-factory      # or: pip install mickro-factory
fac skill install                # optional: teach your coding agent to write recipes
```

You need Python 3.11+, git, macOS or Linux, and [Claude Code](https://claude.com/claude-code) for the
`Claude` agents. `Codex`, `Antigravity` and `OpenCode` work as well. This is an early version, so the
API may still change.

`fac skill install` copies the `mickro-factory` skill into `~/.claude/skills` for Claude Code; add
`--harness codex` or `--harness antigravity` for those (`~/.agents/skills`), `--harness opencode` for
OpenCode (`~/.config/opencode/skills`), and `--project` for this project only. Then you can ask your
agent to "write a recipe that..." and it knows the building blocks, the usual mistakes, and to check
the recipe before running it. The skill is versioned with the library: `fac skill` tells you when an
installed copy is out of date, and `fac skill install` updates it.

## The building blocks

| You write | It means |
| --- | --- |
| `Step("name", Claude(), "prompt")` | an agent does a job |
| `Check("name", "pytest -q")` | a command or function judges the work |
| `Human("name")` | you judge the work, in a terminal window |
| `A >> B` | when A is done, do B |
| `A * B` | A works, B reviews; repeat until B approves |
| `A - "outcome" >> B` | when A ends some other way, do B |
| `each(A, over="tasks")` | do A for every task, in parallel where possible |
| `Merge()` | merge a finished task into the result |
| `Pass("name", "note")` | a placeholder that does nothing, for a step you add later |
| `Flow(...)` | the whole factory, checked before it runs |

## Examples

Every example below is complete. Save it as `factory.py` and run it in a git repository:

```sh
fac run factory.py
```

### 1. One agent

```python
from mickro_factory import Claude, Flow, Step

Hello = Step("hello", Claude(), "Write hello.py that prints 'Hello, factory!'")

factory = Flow(Hello)
```

Your checkout is never touched. The result is on the branch `factory/<run-id>/main`, so look at it with
`git diff main factory/<run-id>/main`.

### 2. One step after another

`>>` passes files from step to step. `outputs` names a file a step must write, and `inputs` hands it to
a later step.

```python
from mickro_factory import Claude, Flow, Step

Spec = Step(
    "spec",
    Claude(),
    "Write a short spec for a command-line todo app.",
    outputs={"spec": "SPEC.md"},
)
Code = Step("code", Claude(), "Implement the spec in Python.", inputs=["spec"])

factory = Flow(Spec >> Code)
```

If `spec` doesn't write `SPEC.md`, it's asked to finish the job before `code` starts.

### 3. Work until it passes

`*` makes a loop: the left side works, the right side judges. Here the judge is your test suite.

```python
from mickro_factory import Check, Claude, Flow, Step

Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Make the failing tests in tests/ pass.")

factory = Flow(Code * Check("tests", "pytest -q"))
```

When the tests fail, their output goes back to the agent. After 5 rounds it gives up; change that with
`(Code * Check(...)).limit(10)`.

### 4. A reviewer agent

Any step can be a judge. A judging agent answers `done`, or `revise` with feedback.

```python
from mickro_factory import Check, Claude, Flow, Step

Code = Step("code", Claude(), "Add a --verbose flag to cli.py.")
Review = Step("review", Claude(), "Review the change strictly. Ask for changes if anything is unclear.")

factory = Flow(Code * Check("tests", "pytest -q") * Review)
```

Tests run first, then the review. If the reviewer asks for changes, the coder works again and the tests
run again.

### 5. Checks written in Python

A check can be a function that returns a list of problems. An empty list means it passed.

```python
from mickro_factory import Check, Claude, Flow, Step


def has_readme(check):
    readme = check.workspace / "README.md"
    if not readme.exists():
        return ["There is no README.md"]
    if "## Usage" not in readme.read_text():
        return ["README.md needs a '## Usage' section"]
    return []


Docs = Step("docs", Claude(), "Document this project in README.md.")

factory = Flow(Docs * Check("readme", has_readme))
```

### 6. You approve

`Human` opens a terminal window with the agent's work. You can read it, chat with the agent, and then
approve, ask for changes or stop.

```python
from mickro_factory import Claude, Flow, Human, Step

Design = Step("design", Claude(), "Propose a database schema in SCHEMA.md.", outputs={"schema": "SCHEMA.md"})
Build = Step("build", Claude(), "Implement the schema as migrations.", inputs=["schema"])

factory = Flow(Design * Human("approve") >> Build)
```

The window opens in Ghostty on macOS; elsewhere `fac review` shows what's waiting for you.

### 7. Talk to an agent

With `interactive=True` the step is a conversation with you. Type `/exit` when you're done.

```python
from mickro_factory import Claude, Flow, Step

Interview = Step(
    "interview",
    Claude(),
    "Interview me about the app I want. Ask one question at a time. Then write REQUIREMENTS.md.",
    outputs={"requirements": "REQUIREMENTS.md"},
    interactive=True,
)
Plan = Step("plan", Claude(), "Write PLAN.md for these requirements.", inputs=["requirements"])

factory = Flow(Interview >> Plan)
```

### 8. Choose a path

A step can end in more ways than `done`. Name them in `routes`, and send each one somewhere with `-`.

```python
from mickro_factory import Claude, Flow, Human, Step

Triage = Step(
    "triage",
    Claude(),
    "Read ISSUE.md. Answer 'done' if you can fix it, or 'unclear' if you need more information.",
    routes=["unclear"],
)
Fix = Step("fix", Claude(), "Fix the issue described in ISSUE.md.")
Ask = Human("clarify", "Add the missing details to ISSUE.md.")

factory = Flow(
    Triage >> Fix,
    Triage - "unclear" >> Ask,
)
```

An outcome with no route ends the run with that outcome, so you see what happened.

### 9. Many tasks at once

The planner writes a task list, and `each` builds every task in its own git worktree. Tasks can depend
on each other, and independent ones run at the same time.

```python
from mickro_factory import Check, Claude, Flow, Merge, Step, TaskFile, each

Plan = Step(
    "plan",
    Claude(),
    "Split the work in GOAL.md into small tasks.",
    outputs={"tasks": TaskFile("tasks.json")},
)
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Do the task.", inputs=["task"])
Build = Code * Check("tests", "pytest -q")

factory = Flow(Plan >> each(Build * Merge(verify="pytest -q"), over="tasks", concurrency=3))
```

`tasks.json` looks like this:

```json
[
  {"id": "parser", "goal": "Parse the config file", "acceptance": ["tests pass"], "depends_on": []},
  {"id": "cli", "goal": "Add the command line", "acceptance": ["--help works"], "depends_on": ["parser"]}
]
```

If you review the plan yourself, Markdown is easier to read. Name the file `tasks.md`, with
`TaskFile("tasks.md")`, and the planner writes it like this:

```markdown
# Plan

Anything before the first task is ignored, so the planner can explain the plan here.

## parser

Parse the config file.

**Acceptance:**
- tests pass

**Depends on:** none

## cli

Add the command line.

**Acceptance:**
- --help works

**Depends on:** parser
```

Each `##` heading is a task id, the text under it is the goal, and the bold labels are the other fields.

If the plan has a mistake, such as a cycle or an unknown dependency, it goes back to the planner. `Merge`
brings each finished task into the result one at a time. If that causes a conflict or breaks the tests,
the agent gets the task back to fix it.

### 10. The whole factory

```python
from mickro_factory import Check, Claude, Flow, Human, Merge, Step, TaskFile, each

Interview = Step(
    "interview",
    Claude(),
    "Ask me what we are building, interview me about it, then write REQUIREMENTS.md.",
    outputs={"requirements": "REQUIREMENTS.md"},
    interactive=True,
)
Plan = Step(
    "plan",
    Claude(),
    "Split the requirements into tasks.",
    inputs=["requirements"],
    outputs={"tasks": TaskFile("tasks.json")},
)
Code = Step("code", Claude(allowed_tools=["Bash(pytest *)"]), "Implement the task with tests.", inputs=["task"])
Review = Step("review", Claude(), "Review the change strictly.", inputs=["task"])

Build = (Code * Check("tests", "pytest -q") * Review).limit(5)
Tasks = each(Build * Merge(verify="pytest -q"), over="tasks", concurrency=4)

factory = Flow(
    Interview >> Plan * Human("approve-plan") >> Tasks >> Check("final", "pytest -q"),
    Tasks - "incomplete" >> Human("help"),
)
```

```sh
fac run factory.py --id shop --budget 20
```

Requirements, then a plan you approve, then every task coded, tested, reviewed and merged, then a final
test run. If some tasks can't be finished, you're asked to help.

### 11. A complete SDLC

The [SDLC starter](src/mickro_factory/starters/sdlc) is a ready-made factory: an interview, a reviewed spec, a reviewed
plan, tasks built test first and reviewed, a review of the whole change, a pull request and a release
plan. You approve at each stage. Copy it into your project and run it:

```sh
fac new factory      # the recipe, its prompts and its skills, in ./factory
fac run factory/factory.py --id shop --budget 30
```

It is meant to be changed: set your commands at the top of `factory.py`, and drop or add stages.
With the skill installed (`fac skill install`), ask Claude Code to do it for you: "set up a factory for this
project".

The heart of it, slightly shortened:

```python
Specified = (Spec * SpecReview).limit(3) * Human("approve-spec")
Planned = (Plan * PlanReview).limit(3) * Human("approve-plan")
Built = each((Code * Tests * Lint * TaskReview).limit(5) * Merge(), over="tasks", concurrency=3)
Hardened = (Harden * Tests * Lint * BranchReview).limit(3)

factory = Flow(Interview >> Specified >> Planned >> Built >> Hardened >> Proposed >> Released >> Deploy >> Monitor)
```

Each prompt is a Markdown file in [`prompts/`](src/mickro_factory/starters/sdlc/prompts), so you edit it as a document.
Deployment and monitoring depend on where you run, so they are placeholders:

```python
Deploy = Pass("deploy", "deploy to staging, run smoke tests, then deploy to production")
```

`Pass` does nothing and is done. Replace it with a `Step`, a `Check` or a nested `Flow`, and the
rest of the factory stays the same.

Its agents use skills by Matt Pocock, Jesse Vincent and Addy Osmani, which come with the starter as
a plugin in [`plugin/`](src/mickro_factory/starters/sdlc/plugin), so you install nothing. Each agent
gets one skill, the one its job needs, and may not use the others: an agent told about four skills
uses none of them well. Pass skills to your own agents the same way:

```python
Claude(plugins=["path/to/plugin"], skills=["sdlc:tdd"], allowed_tools=["Skill"])
```

The starter does not insist on Claude Code: `HARNESS` at the top of `factory.py` says which tool runs
the agents, and `MF_HARNESS` says it without touching the recipe.

```python
HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode
```

### 12. Deep research

The [research starter](src/mickro_factory/starters/research) answers a question instead of changing code.
It asks you what to research, then runs layers of parallel explorers. After each layer an adversarial
critic opens the cited sources, looks for counter-evidence and gives every claim a verdict. The next
layer researches only what the critic found missing or weak. The output is a cited report.

```sh
fac new factory --starter research
fac run factory/factory.py --id market --budget 15
```

The heart of it, slightly shortened:

```python
def layer(number, width):
    Direct = Step(f"direct-{number}", director, ..., outputs={f"questions-{number}": TaskFile(...)}, routes=["enough"])
    Explore = Step(f"explore-{number}", explorer, ..., inputs=["brief", "task"])
    Explored = each(
        (Explore * Check(f"sourced-{number}", sourced(number))).limit(3) * Merge(...), over=f"questions-{number}"
    )
    Challenge = Step(f"challenge-{number}", critic, ..., outputs={f"critique-{number}": ...}, session="fresh")
    return Direct, Explored, Challenge


layers = [layer(number, WIDTH[number - 1]) for number in range(1, LAYERS + 1)]
line = Scope
for Direct, Explored, Challenge in layers:
    line = line >> Direct >> Explored >> Challenge

Reported = (Report * Check("cited", cited) * Audit).limit(3) * Human("approve-report")
factory = Flow(line >> Reported, *(Direct - "enough" >> Reported for Direct, _, _ in layers[1:]))
```

A recipe is Python, so a loop can build as many layers as you set in `LAYERS`.

### 13. R&D within a budget

The [venture starter](src/mickro_factory/starters/venture) improves a solution whose quality you can
measure. It funds directions in rounds, like startups: six get one experiment, the best three get two
more, and the winner is merged only if it also beats your baseline on data no agent has seen. The
others are defunded, not deleted: their work stays on a branch, and their lessons in the result.

```sh
fac new factory --starter venture
fac run factory/factory.py --id faster --budget 70
```

Agents do the research, and Python decides who is funded, from scores made in a sandbox:

```python
WIDTH = (6, 3)  # directions in each round
DEPTH = (1, 2)  # experiments each of them gets in that round
```

It needs an evaluator and a holdout before the first run;
[its README](src/mickro_factory/starters/venture/README.md) says how to prepare them.

### 14. Reusable prompts

```python
from mickro_factory import Claude, Flow, PromptTemplate, Step

REVIEW = PromptTemplate("""
    Review the change as a {role}.
    Report at most {limit} problems, the most serious first.
""")

Security = Step("security", Claude(), REVIEW.fill(role="security engineer", limit=5))
Style = Step("style", Claude(), REVIEW.fill(role="maintainer who cares about readability", limit=3))

factory = Flow(Security >> Style)
```

Only `{name}` is a placeholder, so you can paste JSON as it is. Write `{{name}}` for a literal `{name}`.

Longer prompts read better as Markdown files. Put them in a `prompts/` folder beside the recipe:

```python
from mickro_factory import Claude, Flow, Prompts, Step

prompts = Prompts("prompts")  # found beside this file

Spec = Step("spec", Claude(), prompts.spec)  # prompts/spec.md
Review = Step("spec-review", Claude(), prompts.spec_review)  # prompts/spec-review.md
```

A missing file is an error when the recipe loads, with the list of prompts it found.

### 15. Try it without agents

`Scripted` stands in for an agent, so you can try a factory without Claude and without cost, in tests
for example:

```python
import asyncio

from mickro_factory import Check, Flow, Reply, Scripted, Step


def write_code(turn):
    (turn.cwd / "add.py").write_text("def add(a, b):\n    return a + b\n")
    return Reply("done", summary="Wrote add.py")


Code = Step("code", Scripted(write_code), "Write add.py.")
factory = Flow(Code * Check("compiles", "python3 -m py_compile add.py"))

if __name__ == "__main__":
    result = asyncio.run(factory.run(isolate=False))
    print(result.status)  # done
```

Run it with `python factory.py` in an empty folder.

## Running a factory

```sh
fac check factory.py                           # validate it and show its graph, without running anything
fac run factory.py --id shop --budget 20       # run it, with a cost limit in USD
fac run factory.py --budget-tokens 5000000     # or a limit in tokens, or both
fac run factory.py --input idea="A todo app"   # give the flow an input
fac list runs                                  # what ran, and how it ended
fac list agents --id shop                      # every agent of a run
fac watch --id shop code                       # follow one agent live
fac watch --id shop --all                      # a terminal tab for every agent
fac top --id shop                              # browse tasks, their progress and activity
fac chat --id shop code                        # open an agent's conversation yourself
fac inbox                                      # what's waiting for you
fac review --id shop                           # answer it
fac stop --id shop                             # stop it from another terminal
fac resume                                     # continue a run that stopped
fac retry --id shop tasks                      # then resume: tasks that did not finish run again
```

While it runs you see every step and task, its round, time and cost, such as `$0.42 · 152k tok`: dollars
where the price is known, and tokens (everything the model read, cached or not, plus what it wrote). A
`+`, as in `$0.42+`, means some turns used tokens of an unknown price. Tasks are listed after the
tasks they need, with what they still wait for.

`fac top` is an interactive viewer for a running or finished run: pick a task to see its goal,
acceptance criteria, the progress its agent reported, dependencies, every round of each stage, its
session ids, and what its agent is doing. Press Enter to read the whole session, `y` to copy it or the
text you selected with the mouse, `n` for the next task that needs you, `f` to filter, `w` to follow an
agent, `c` to open its conversation, `r` to answer a review, `T` to run a task again, `R` to resume
the run, and `q` to quit. It needs one extra package: `pip install 'mickro-factory[tui]'`.

From Python:

```python
result = await factory.run({"idea": "A todo app"}, workspace="path/to/repo", budget_usd=20)
print(result.status, result.branch)
```

## Other agents: Codex, Antigravity and OpenCode

`Claude` is one harness among four. `Codex` runs OpenAI's [Codex CLI](https://developers.openai.com/codex)
(`codex exec`), `Antigravity` runs Google's [Antigravity CLI](https://antigravity.google/docs/cli/headless)
(`agy -p`), and `OpenCode` runs [OpenCode](https://opencode.ai) (`opencode run`). Mix them freely, for
example one agent writes and another reviews:

```python
from mickro_factory import Antigravity, Check, Claude, Codex, Flow, OpenCode, Step

Code = Step("code", Codex(config={"model_reasoning_effort": "medium"}), "Add a --verbose flag to cli.py.")
Review = Step("review", Antigravity(allow=["command(pytest)"]), "Review the change strictly.")
Polish = Step("polish", Claude(), "Tidy the docstrings you touched.")

factory = Flow(Code * Check("tests", "pytest -q") * Review >> Polish)
```

| | `Claude` | `Codex` | `Antigravity` | `OpenCode` |
| --- | --- | --- | --- | --- |
| Final status, summary, feedback | yes | yes (`--output-schema`) | yes (`--json-schema`) | yes, asked for in the prompt |
| Continues its conversation | yes | yes (`exec resume`) | yes (`--conversation`) | yes (`--session`) |
| Tokens | yes | yes | yes | yes |
| Dollars | yes, reported by Claude | with `price=(input, output)` | with `price=(input, output)` | yes, reported by OpenCode |
| Interactive steps, chat in `fac review` | yes | yes | yes | yes |
| Permissions | `allowed_tools` | `sandbox` (read-only, workspace-write, ...) | `mode`, `allow=["command(git)"]` | `permissions`, as OpenCode's own rules |
| Extra instructions | `system_prompt` | `instructions` | `instructions` (put before the prompt) | `instructions` (put before the prompt) |

Some things to know:

- Log in first: `codex login`, or run `agy` once, or `opencode auth login`.
- Codex and agy report tokens, not dollars. To see and budget their turns in dollars, give a price in
  USD per million input and output tokens: `Codex(model="...", price=(1.25, 10.0))`. Without one, their
  turns count towards a token budget but not a dollar budget, and `fac run` says so when it starts.
- Unattended Codex turns never ask for approval: a command its sandbox refuses simply fails. Use
  `config={"sandbox_workspace_write.network_access": True}` to let commands reach the network.
- A headless `agy` turn can't ask either: an action that needs approval is refused, and the agent goes
  on. Allow commands with rules like `command(pytest)`.
- An OpenCode turn runs on a private server, so its conversations are its own. Its configuration is
  written to a file and merged with your own OpenCode settings; the recipe's rules come last.
- After an interactive step, reopening the conversation uses `codex resume --last` or
  `agy --continue`, because these tools choose their own conversation ids.
- In Docker, the image must contain the tool (for Codex, `npm install -g @openai/codex`) and the
  `env_file` its login, such as `CODEX_API_KEY=...`. Codex's own sandbox may not work inside a
  container; the container is the sandbox then, so use `Codex(sandbox="danger-full-access")`. The image
  in `docker/` has only Claude Code, and agy has no documented way to log in from a file or variable
  except Google Cloud credentials.

### One agent, whichever harness

`agent` builds the same agent for the harness you name, so a recipe can be run by another tool
without rewriting it. `MF_HARNESS` names it for the whole run:

```python
import os

from mickro_factory import agent

HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode

builder = agent("tdd", harness=HARNESS, plugin="path/to/plugin", allowed=["Read", "Bash(pytest *)"])
```

The agent gets one skill, and only that one: Claude Code may not use the plugin's other skills, and
OpenCode hides them from the model. Codex and Antigravity have no skills of their own, so they get
the skill's text in the agent's prompt. The commands it may run become the permissions their tool
understands; Codex cannot restrict commands, so its sandbox is what bounds it.

The [starters](#11-a-complete-sdlc) do this: one line says which harness runs the agents.

## When things go wrong

Stop a run any way you like: Ctrl‑C, closing the window, `fac stop`, a crash or a reboot. `fac resume`
continues it:

- finished steps aren't repeated;
- interrupted agents continue their own conversation, and check what they'd already done;
- no agent of the old run is left running;
- network errors are retried; if you hit your usage limit, the run stops with `usage limit` and, for
  Claude, tells you when the limit resets. Run `fac resume` then.

A step the flow went on from keeps its outcome: tasks that did not finish and were handed to `help`
stay unfinished. Once you have fixed the cause, block `help`, run `fac retry tasks` and resume; only
the unfinished tasks run again.

An agent may have done something outside the workspace just before a crash, such as opening a pull
request. Steps like that should check first.

## Running agents in a sandbox

By default agents run on your machine with the permissions you give them (`allowed_tools`). A sandbox
confines each agent turn and each check instead. Pass one to `Flow(..., sandbox=...)` or to a single
`Step` or `Check`.

| Sandbox | Runs on | Files it can change | Network | Setup |
| --- | --- | --- | --- | --- |
| `Host()` (default) | anywhere | anything you can | open | none |
| `Docker(image)` | macOS, Linux | the workspace and its own home; sees nothing else | open, `"none"`, or a network you control | Docker, an image, a token |
| `Podman(image)` | Linux; macOS with `podman machine` | as Docker | as Docker | Podman, an image, a token |
| `Seatbelt()` | macOS | the workspace and its own home; your home folder is hidden | open, none, or a list of HTTPS hosts | nothing to install, a token |
| `Bubblewrap()` | Linux | the workspace and its own home; your home folder is hidden | open or none | the `bubblewrap` package, a token |

In all of them the repository's history is read-only, so agents leave their changes uncommitted, and
only agents get the token, not your tests. Containers use the tools in their image; `Seatbelt` and
`Bubblewrap` use the programs installed on your machine and start almost instantly. A container is a
stronger wall: `Seatbelt` and `Bubblewrap` share your kernel and, if the network is open, your network.

Every sandbox gives each conversation a home of its own, so your own Claude login isn't visible inside.
Get a token once and save it in a private file:

```sh
claude setup-token        # save it as CLAUDE_CODE_OAUTH_TOKEN=... in ~/.config/factory.env
```

### Docker and Podman

Build the image from [`docker/`](https://github.com/micmurawski/mickro-factory/tree/main/docker):

```sh
docker build -t mickro-factory docker
```

```python
from mickro_factory import Claude, Docker, Flow, Step

box = Docker("mickro-factory", env_file="~/.config/factory.env")
Code = Step("code", Claude(), "Implement the TODOs in app.py.")

factory = Flow(Code, sandbox=box)
```

Each agent turn and each check then runs in its own short-lived container. It sees only the workspace,
and the repository's history read-only.

Containers still have network access, so an agent could send your code elsewhere. Review merged code
before you run it on your machine. Your tests rarely need the network; take it away from them only:

```python
box = Docker("mickro-factory", env_file="~/.config/factory.env", checks_network="none")
```

`Podman("mickro-factory", ...)` takes the same options. Build the image with `podman build`; files that
agents write stay yours (`--userns=keep-id`).

### Seatbelt (macOS)

macOS's built-in sandbox, which Claude Code itself uses for its commands. Agents can change only the
workspace and their own home, can't read your home folder apart from the programs on your `PATH`, and
can't signal other programs, control other apps or reach the Docker socket:

```python
from mickro_factory import Seatbelt

box = Seatbelt(
    env_file="~/.config/factory.env",
    network=["api.anthropic.com"],  # True (default), False, or the hosts HTTPS may reach
    env={"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
)
```

With a list of hosts, each command gets its own HTTPS proxy, and the sandbox lets it connect to nothing
else: not other hosts, not services on your machine, not even DNS. Programs must honour `HTTPS_PROXY`,
as Claude Code, git, curl, pip and npm do. Add your package registries, e.g. `"pypi.org"` and
`"files.pythonhosted.org"`, if your checks install packages. `*.example.com` allows subdomains and
`example.com:8443` another port.

macOS doesn't let a sandboxed program start a sandbox of its own, so turn off an agent's own command
sandbox inside `Seatbelt` (Claude Code's is off unless you enable it; Codex needs
`--sandbox danger-full-access`).

More options: `writable=[...]` for a shared cache, `readable=[...]` for files in your home folder that
the agent needs, `hide=[...]` for the folders to hide (`["~"]` by default), `home=` and `read_only=` as
for Docker.

### Bubblewrap (Linux)

The same on Linux, with [bubblewrap](https://github.com/containers/bubblewrap) (`apt install bubblewrap`):
the file system is read-only except the workspace and the agent's home, your home folder is empty, and
processes are private to the sandbox.

```python
from mickro_factory import Bubblewrap

box = Bubblewrap(env_file="~/.config/factory.env", network=True)  # or False
```

A list of hosts isn't supported here yet; use `Seatbelt` or a container network you control.

## Good to know

- **Trust prompt.** Claude asks whether you trust a folder the first time it opens there. Answer once
  for everything the factory does:
  `mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude`, then choose "Yes" and type `/exit`.
- **Where things are kept.** Runs live in `~/.mickro-factory/runs/<run-id>`. That includes prompts and
  agent output, which can contain private data. Worktrees and branches are kept until you remove them.
- **Budgets are approximate.** They're checked before each agent turn, so a run can go slightly over.
- **Agents need permission for commands.** `Claude` may edit files; list any commands it may run in
  `allowed_tools`, such as `["Bash(pytest *)"]`. If you are asked too often, run with
  `--permissions auto`, which lets the agent's own automatic review decide about the rest;
  `--permissions unsafe` skips every check and belongs in a sandbox.
- **Expressions are only plans.** `A >> B` on its own does nothing; pass it to `Flow(...)`, which also
  rejects mistakes such as a missing input before anything runs.
- **Other agents.** `Claude`, `Codex` and `Antigravity` are built in. To use another tool, implement
  the `Harness` protocol.

## License

[MIT](https://github.com/micmurawski/mickro-factory/blob/main/LICENSE)
