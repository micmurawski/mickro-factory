# Bring people into the loop

People take part in two ways: a `Human` judges work, and an interactive `Step` is a conversation with
an agent. Either way, the run waits for an answer, which you give with `fac review` in any terminal.
Requests are files in the run directory, so they survive a crash or a reboot.

## Approve work: Human

```python
from mickro_factory import Claude, Flow, Human, Step

Design = Step("design", Claude(), "Propose a database schema in SCHEMA.md.", outputs={"schema": "SCHEMA.md"})
Build = Step("build", Claude(), "Implement the schema as migrations.", inputs=["schema"])

factory = Flow(Design * Human("approve", "Is the schema right?") >> Build)
```

`Human(name, instructions="")` shows you the instructions, the agent's summary and any feedback, the
files the work produced, and the changes since the run (or the task) started. You choose:

| Key | Choice | Outcome |
| --- | --- | --- |
| `a` | approve | `done` |
| `r` | request changes, with a description | `revise`: the agent works again with your words |
| `b` | block, with an optional reason | `blocked` |
| `c` | chat: reopen the agent's conversation | |
| `v` | view the files, in `$PAGER` (default `less`) | |
| `d` | the full diff | |
| `q` | quit and decide later | the request stays pending |

Use a `Human` as the reviewer of a loop (`Work * Human(...)`) so that "request changes" goes back to
the agent. Elsewhere, route its outcomes yourself; an unrouted `revise` or `blocked` ends the run.

You may edit the files yourself, or ask the agent to in the chat, before approving. Approval takes the
files as they are then, and checks them again: an output that became invalid sends the work back.

## Talk to an agent

With `interactive=True` the step is a conversation with you in a terminal window. Type `/exit` when
you're done.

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

When you leave the conversation and every declared output exists, at least one of them written since
the step began, the step is `done`. Otherwise you are asked what to do: `a` accept the result as it
is, `b` block, `c` continue the conversation, `v` view the files, or `q` decide later. Interactive
steps work with `Claude`, `Codex`, `Antigravity` and `OpenCode`.

## Answer from any terminal

```sh
fac inbox                      # one `fac review` command per pending request
fac review                     # answer the oldest request, from any run
fac review --id shop           # the oldest of one run
fac review --id shop design    # a particular agent's request
```

While a run waits, its progress display shows the command that answers it, and `fac list runs` shows
the run as `waiting for you`. `fac top` jumps to the next request with `n` and opens it with `r`.

## Windows

The run opens a window for each request, one at a time: the next opens when the previous one is
answered or closed. On macOS with [Ghostty](https://ghostty.org) installed, windows open in Ghostty.
Anywhere else nothing opens, and you use the command shown.

Choose another behaviour for a run, or for the whole process:

```python
from mickro_factory import DefaultTerminal, NoTerminal

result = await factory.run(terminal=NoTerminal())   # never open windows for this run
DefaultTerminal.use(NoTerminal())                     # or for every run in this process
```

A terminal is any object with `open(command, *, cwd, title)` that starts `command` in a new window and
returns without waiting (the `Terminal` protocol). Raise `TerminalError` if it cannot; the request
stays pending and the command is still shown.

## In a sandbox

Chats and interactive steps run in the same sandbox as the agent. Closing the window ends the sandboxed
conversation too, and reopening it later continues the same conversation.
