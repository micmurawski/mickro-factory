# Use Codex and Antigravity

`Claude` is one harness among three. `Codex` runs OpenAI's [Codex CLI](https://developers.openai.com/codex)
(`codex exec`), and `Antigravity` runs Google's
[Antigravity CLI](https://antigravity.google/docs/cli/headless) (`agy`). Mix them freely; for example
one agent writes and another reviews:

```python
from mickro_factory import Antigravity, Check, Claude, Codex, Flow, Step

Code = Step("code", Codex(config={"model_reasoning_effort": "medium"}), "Add a --verbose flag to cli.py.")
Review = Step("review", Antigravity(allow=["command(pytest)"]), "Review the change strictly.")
Polish = Step("polish", Claude(), "Tidy the docstrings you touched.")

factory = Flow(Code * Check("tests", "pytest -q") * Review >> Polish)
```

Log in first: `codex login`, or run `agy` once.

## How they compare

| | `Claude` | `Codex` | `Antigravity` |
| --- | --- | --- | --- |
| Final status, summary, feedback | yes (`--json-schema`) | yes (`--output-schema`) | yes (`--json-schema`) |
| Continues its conversation | yes (`--resume`) | yes (`exec resume`) | yes (`--conversation`) |
| Tokens | yes | yes | yes |
| Dollars | yes, reported by Claude | with `price=(input, output)` | with `price=(input, output)` |
| Interactive steps and chats | yes | yes | yes |
| Permissions | `allowed_tools`, `permission_mode` | `sandbox` (read-only, workspace-write, danger-full-access) | `mode`, `allow=["command(git)"]` |
| Extra instructions | `system_prompt` | `instructions` | `instructions` (put before the prompt) |

All three options are in the [harness reference](../reference/harnesses.md).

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

## Conversations

Codex and `agy` choose their own conversation ids. The factory keeps a map in the conversation's home,
so later rounds, resumed runs and chats continue the right conversation. If the conversation cannot
be reopened, a new one starts. After an interactive step, whose id the factory never sees, reopening
the conversation uses `codex resume --last` or `agy --continue`: the newest conversation.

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
