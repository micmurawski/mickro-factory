# Harnesses

A harness runs one agent turn. The factory gives it a `Turn`; it starts the agent through
`turn.launcher`, so the agent stays in the step's sandbox, and returns a `Reply`.

| Harness | Runs | Final answer | Continues with | Tokens | Dollars |
| --- | --- | --- | --- | --- | --- |
| `Claude` | `claude -p --output-format stream-json` | `--json-schema` | `--resume <session>` | yes, subagents included | reported by Claude Code |
| `Codex` | `codex exec --json` | `--output-schema` | `codex exec resume <thread>` | yes | with `price` |
| `Antigravity` | `agy --print --output-format stream-json` | `--json-schema` | `--conversation <id>` | yes | with `price` |
| `Scripted` | your function | its `Reply` | | what it returns | what it returns |

Every harness:

- constrains the final answer to the statuses the step allows, with `feedback` and `summary`;
- reports what the agent says, its tool calls and their results to `fac watch`;
- raises `TransientError` for network and overload errors (retried after 10, 60 and 180 seconds),
  and `UsageLimitReached` when the account's usage limit or quota is reached (the run stops,
  resumable);
- starts a new conversation if an old one cannot be reopened.

## Claude

```python
Claude(model=None, system_prompt=None, skills=(), plugins=(), hooks=None,
       permission_mode="acceptEdits", allowed_tools=(), extra_args=(), executable="claude")
```

| Option | Becomes |
| --- | --- |
| `model` | `--model` |
| `system_prompt` | `--append-system-prompt` |
| `skills` | "Use these skills when they apply: ..." added to the system prompt |
| `plugins` | `--plugin-dir`, one per directory |
| `hooks` | `--settings '{"hooks": ...}'` |
| `permission_mode` | `--permission-mode` (`acceptEdits` lets it edit files without asking) |
| `allowed_tools` | `--allowedTools`, such as `["Bash(pytest *)", "Skill"]`; read access to the step's inputs is added |
| `extra_args` | added to every command, interactive ones included |
| `executable` | the program to run |

Tokens count every model the turn used: input, cache reads and cache writes as tokens read, and
output. The dollar cost is Claude Code's `total_cost_usd`.

## Codex

```python
Codex(model=None, instructions=None, sandbox="workspace-write", config={}, extra_args=(),
      executable="codex", price=None)
```

| Option | Becomes |
| --- | --- |
| `model` | `--model` |
| `instructions` | `-c developer_instructions=...`, added to Codex's own |
| `sandbox` | `-c sandbox_mode=...`: `read-only`, `workspace-write` or `danger-full-access` |
| `config` | more `-c key=value` overrides of `~/.codex/config.toml`, written as TOML |
| `extra_args` | added to every command |
| `price` | `(input, output)` in USD per million tokens; cached input counts at the input price |

Unattended turns use `approval_policy="never"`; interactive ones `"on-request"`.

## Antigravity

```python
Antigravity(model=None, effort=None, instructions=None, mode="accept-edits", allow=(), settings={},
            extra_args=(), executable="agy", price=None)
```

| Option | Becomes |
| --- | --- |
| `model` | `--model` (see `agy models`) |
| `effort` | `--effort`: `low`, `medium`, `high`, `xhigh` or `max`, depending on the model |
| `instructions` | put before the prompt when a conversation starts |
| `mode` | `--mode`: `accept-edits`, `auto`, `plan`, or `""` to leave it to your settings |
| `allow` | `permissions.allow` rules in `--settings`, such as `command(pytest)` or `read_file(/data)` |
| `settings` | more `settings.json` keys for these sessions, in `--settings` |
| `extra_args` | added to every command, e.g. `["--dangerously-skip-permissions"]` inside Docker |
| `price` | `(input, output)` in USD per million tokens |

Interactive steps start `agy --prompt-interactive`.

## Scripted

```python
Scripted(function, chat=None)
```

`function(turn)` returns a `Reply`, or an awaitable of one. It is never sandboxed. `chat` is a command
that stands in for an agent's conversation, for interactive steps and chats; the session id is added
as its last argument. See [Test recipes without agents](../guides/testing.md).

## The Harness protocol

To use another tool, write a class with these methods:

```python
class Harness(Protocol):
    async def run(self, turn: Turn) -> Reply: ...
    def chat_command(self, turn: Turn) -> list[str] | None: ...   # reopen this turn's conversation
    def start_command(self, turn: Turn) -> list[str]: ...          # begin an interactive step
```

- `run` performs one turn. Start processes with `await turn.launcher.run(command, stdin=..., timeout=turn.timeout, on_line=...)`
  so they run in the sandbox and stop with the run. Raise `TransientError` (from
  `mickro_factory.models`) to have the turn retried, `UsageLimitReached` to stop the run. With
  `turn.resume` the conversation `turn.session_id` should continue, though it may be unknown if it
  was stopped very early.
- `chat_command` is the command a person runs to reopen the conversation, or `None` if there is none.
- `start_command` is the command that runs an interactive step with a person.
- `conversation(turn)` is optional, for tools that choose their own conversation ids: the tool's id, or
  `None` while it is unknown. Without it, `turn.session_id` is shown to people.
- To show activity in `fac watch`, call `turn.report(kind, text)` with `kind` one of `text`, `tool`,
  `result`, `output` or `note`.

`price`, if your harness has the attribute, is used to warn when a dollar budget cannot count its
turns.

### Turn

| Field | Holds |
| --- | --- |
| `step` | The step's name. |
| `prompt` | The full prompt, including feedback, inputs, outputs and the allowed statuses. |
| `cwd` | The workspace. |
| `session_id` | The factory's id for this conversation. |
| `resume` | Whether `session_id` already exists. |
| `outcomes` | The statuses the agent may return. |
| `launcher` | Runs processes in the step's sandbox; `launcher.home()` is the conversation's home as the sandbox sees it. |
| `readable` | Directories outside `cwd` that hold inputs. |
| `inputs` | The step's inputs, loaded. |
| `feedback` | The feedback this turn addresses. |
| `timeout` | Seconds the turn may take. |
| `permissions` | The run's mode, `safe`, `auto` or `unsafe`, for the harness to translate; see [permissions](../guides/permissions.md). |
| `report` | `report(kind, text)`, for `fac watch`. |

### Reply

| Field | Holds |
| --- | --- |
| `status` | One of `turn.outcomes`, or `failed`. Anything else fails the step. |
| `feedback` | What should change, or why it is blocked. |
| `summary` | What was done; shown to reviewers and people. |
| `cost_usd` | Dollars; `None` means the turn used tokens of an unknown price. |
| `tokens_in` | Everything the model read, cached or not. |
| `tokens_out` | Everything it wrote. |
