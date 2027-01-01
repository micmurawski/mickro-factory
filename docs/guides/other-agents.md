# Use Codex, Antigravity and OpenCode

`Claude` is one harness among four. `Codex` runs OpenAI's [Codex CLI](https://developers.openai.com/codex)
(`codex exec`), `Antigravity` runs Google's
[Antigravity CLI](https://antigravity.google/docs/cli/headless) (`agy`), and `OpenCode` runs
[OpenCode](https://opencode.ai) (`opencode run`). Mix them freely; for example
one agent writes and another reviews:

```python
from mickro_factory import Antigravity, Check, Claude, Codex, Flow, OpenCode, Step

Code = Step("code", Codex(config={"model_reasoning_effort": "medium"}), "Add a --verbose flag to cli.py.")
Review = Step("review", Antigravity(allow=["command(pytest)"]), "Review the change strictly.")
Polish = Step("polish", Claude(), "Tidy the docstrings you touched.")

factory = Flow(Code * Check("tests", "pytest -q") * Review >> Polish)
```

Log in first: `codex login`, or run `agy` once. OpenCode logs in with `opencode auth login`, or with
the provider of your choice.

## How they compare

| | `Claude` | `Codex` | `Antigravity` | `OpenCode` |
| --- | --- | --- | --- | --- |
| Final status, summary, feedback | yes (`--json-schema`) | yes (`--output-schema`) | yes (`--json-schema`) | yes, asked for in the prompt |
| Continues its conversation | yes (`--resume`) | yes (`exec resume`) | yes (`--conversation`) | yes (`--session`) |
| Tokens | yes | yes | yes | yes |
| Dollars | yes, reported by Claude | with `price=(input, output)` | with `price=(input, output)` | yes, reported by OpenCode |
| Interactive steps and chats | yes | yes | yes | yes |
| Permissions | `allowed_tools`, `permission_mode` | `sandbox` (read-only, workspace-write, danger-full-access) | `mode`, `allow=["command(git)"]` | `permissions`, as OpenCode's own rules |
| Extra instructions | `system_prompt` | `instructions` | `instructions` (put before the prompt) | `instructions` (put before the prompt) |

All four options are in the [harness reference](../reference/harnesses.md).

## Codex

```python
from mickro_factory import Codex

Codex(
    model=None,                    # --model
    instructions=None,             # added to Codex's own, as developer_instructions
    sandbox="workspace-write",     # read-only, workspace-write or danger-full-access
    config={},                     # more -c key=value overrides of ~/.codex/config.toml
    extra_args=(),
    executable="codex",
    price=None,                    # (input, output) in USD per million tokens
)
```

- Unattended Codex turns never ask for approval: a command its sandbox refuses simply fails.
- Let commands reach the network with `config={"sandbox_workspace_write.network_access": True}`.
- Files outside the workspace, such as the inputs a step reads, are readable in every Codex sandbox
  mode.

## Antigravity

```python
from mickro_factory import Antigravity

Antigravity(
    model=None,                    # --model (see `agy models`)
    effort=None,                   # --effort: low, medium, high, xhigh or max, depending on the model
    instructions=None,             # put before the prompt when a conversation starts
    mode="accept-edits",           # --mode: accept-edits, auto, plan, or "" for your own setting
    allow=(),                      # permission rules such as "command(pytest)" or "read_file(/data)"
    settings={},                   # more settings.json keys for these sessions, with --settings
    extra_args=(),
    executable="agy",
    price=None,
)
```

- A headless `agy` turn can't ask either: an action that needs approval is refused, and the agent goes
  on. Allow commands with rules like `command(pytest)`.
- `allow`, and read access to the step's inputs, become `permissions.allow` in `--settings`, which may
  replace the list in your own `settings.json` for that session. Repeat rules you rely on in `allow`.
- `agy` has no system-prompt flag, so `instructions` are put before the first prompt of a
  conversation.

## OpenCode

```python
from mickro_factory import OpenCode

OpenCode(
    model=None,                    # --model, as provider/model
    agent=None,                    # --agent: build, plan or general
    instructions=None,             # put before the prompt
    skills=(),                     # directories that hold skills
    permissions=(),                # rules such as {"action": "shell", "resource": "pytest *", ...}
    config={},                     # more of OpenCode's own configuration
    extra_args=(),
    standalone=True,               # a private server, so this agent's conversations are its own
    executable="opencode",
)
```

- A turn runs `opencode run --format json`, and reads the answer out of the agent's last message.
- The configuration of the turn is written to a file in the conversation's home, and OpenCode is
  pointed at it with `OPENCODE_CONFIG`. It is merged with OpenCode's own settings, so the model and
  the providers are yours; the rules of the recipe come last, and the last rule that matches wins.
- A private server is started for the turn, so the agent's conversations are its own. With
  `standalone=False` the background service is used instead.
- In `safe` mode an agent may read and edit its workspace, read its inputs and skills, and do what
  `permissions` allows; the rest is refused. In `auto` and `unsafe` mode everything that is not
  denied is approved. An agent with `agent="plan"` never edits, whatever the mode.
- OpenCode reports what a turn cost, so a dollar budget counts it.
- The skills are a directory on disk: it must be readable where the agent runs, so mount the plugin
  in a container.

## One agent, whichever harness

A recipe that names its harness in one place can be run by another tool without rewriting it. The
`agent` helper builds the same agent for the harness you name, and `MF_HARNESS` names it for the whole
run:

```python
import os

from mickro_factory import agent

HARNESS = os.environ.get("MF_HARNESS", "claude")  # claude, codex, antigravity or opencode

builder = agent("tdd", harness=HARNESS, plugin="path/to/plugin", allowed=["Read", "Bash(pytest *)"])
```

The agent gets one skill, and only that one: Claude Code may not use the plugin's other skills, and
OpenCode hides them from the model. Codex and Antigravity have no skills of their own, so they get
the skill's text in their prompt.

The commands it may run become the permissions their tool understands. Codex cannot restrict
commands, so its sandbox is what bounds it.

The [starters](../guides/sdlc.md) do this: one line at the top of `factory.py` says which harness runs
the agents.

## Conversations

OpenCode's conversation ids are the factory's own. Codex and `agy` choose theirs; the factory keeps a map in the
conversation's home, so later rounds, resumed runs and chats continue the right conversation. If the
conversation cannot be reopened, a new one starts. After an interactive step, whose id the factory
never sees, reopening the conversation uses `codex resume --last` or `agy --continue`: the newest
conversation.

## Costs

Codex and `agy` report tokens, not dollars. To see and budget their turns in dollars, give a price:
`Codex(price=(1.25, 10.0))`. Without one, their turns count towards a token budget but not a dollar
budget. See [Budget tokens and dollars](budgets.md).

## In a sandbox

See [other agents in a sandbox](sandboxes.md#other-agents-in-a-sandbox). In short: the image must
contain the tool and the `env_file` its login, and Codex's own sandbox should be off
(`sandbox="danger-full-access"`) inside a container or `Seatbelt`.

## Another tool

To use an agent that isn't built in, write a class with the [`Harness`](../reference/harnesses.md#the-harness-protocol)
methods: `run(turn)`, `chat_command(turn)` and `start_command(turn)`.
