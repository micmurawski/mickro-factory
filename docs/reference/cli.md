# CLI

```text
fac [--home DIR] [--version] COMMAND      (also installed as: mickro-factory)
```

`--home` is where runs are stored: `$MICKRO_FACTORY_HOME`, else `~/.mickro-factory`. Commands that take
`--id` without one use the most recently active run.

| Command | Does |
| --- | --- |
| `run RECIPE.PY[:FLOW] [--id ID] [--workspace DIR] [--input NAME=VALUE …] [--budget USD] [--budget-tokens N] [--permissions MODE] [--in-place] [--quiet]` | Start a recipe, or continue an interrupted run. |
| `new [DIRECTORY] [--starter sdlc\|sdlc-github-review\|pull-requests\|research\|venture]` | Start a recipe from a starter, in a new folder. |
| `check RECIPE.PY[:FLOW] [--input NAME=VALUE …]` | Validate a recipe without running anything, and print its graph. |
| `resume [--id ID] [--budget USD] [--budget-tokens N] [--permissions MODE] [--quiet]` | Continue an unfinished run where it stopped. |
| `stop [--id ID] [--wait SECONDS]` | Stop a running run as Ctrl-C in its window would; resume it later. |
| `retry [STEP …] [--id ID]` | Run steps again on the next resume, such as tasks that did not finish; without `STEP`, list them. |
| `list runs` | Every run: id, flow, state, start time and cost. |
| `list agents [--id ID]` | Every step and task of a run: state, stage, round, time and cost. |
| `watch [AGENT] [--id ID] [--all]` | Follow an agent live, or look back at what it did. |
| `chat AGENT[/STAGE] [--id ID]` | Open an agent's conversation, to look into it or continue it by hand. |
| `top [--id ID]` | See every task of a run and what it is doing, live or afterwards. Needs the `tui` extra. |
| `inbox` | List what is waiting for you, as `fac review` commands. |
| `review [AGENT] [--id ID]` | Answer a request: the oldest one, of all runs unless `--id` is given. |
| `skill [install] [--harness NAME] [--project]` | Show, or install, the skill that teaches coding agents to write recipes. |

Run any command with `--help` for its options. Errors print `fac: <message>` and exit with 2;
Ctrl-C exits with 130.

## fac run

```text
fac run RECIPE.PY[:FLOW] [--id ID] [--workspace DIR] [--input NAME=VALUE …]
        [--budget USD] [--budget-tokens N] [--permissions safe|auto|unsafe]
        [--in-place] [--quiet]
```

| Option | Meaning |
| --- | --- |
| `RECIPE.PY[:FLOW]` | The recipe file. It must define one top-level flow, or name one after `:`. The file is executed. |
| `--id ID` | Name of the run (default: 8 random hex digits). An unfinished run with this id is continued; a finished one is an error. |
| `--workspace DIR` | The git repository to work on (default: the current directory). It must be the repository's root, with at least one commit. |
| `--input NAME=VALUE` | A run input, available to steps as the artifact `NAME`. Repeat for more. |
| `--budget USD` | Stop starting agent turns after spending this many dollars. |
| `--budget-tokens N` | Stop starting agent turns after using this many tokens. |
| `--permissions MODE` | What agents may do without asking: `safe` (default), `auto` or `unsafe`. See [permissions](../guides/permissions.md). |
| `--in-place` | Work in the directory itself, without git isolation. `each` with worktrees is not possible then. |
| `--quiet` | Hide the progress display. Requests for a person are still printed. |

It prints the run's status and branch (or workspace) on the last line, and exits 0 when the run ended
`done`, 1 otherwise. SIGTERM and SIGHUP stop it as cleanly as Ctrl-C. It saves `launch.json` in the
run directory for `fac resume`.

## fac new

```text
fac new [DIRECTORY] [--starter sdlc|sdlc-github-review|pull-requests|research|venture]
```

Copies a starter recipe into `DIRECTORY` (default `factory`), which must be new or empty, and prints
the next steps. A starter is `factory.py`, `prompts/`, `plugin/` and `README.md`:

- `sdlc`, the default: the [SDLC recipe](../guides/sdlc.md), from an interview to merged code;
- `research`: the [research recipe](../guides/research.md), from a question to a cited, challenged report;
- `venture`: the [venture recipe](../guides/venture.md), from a goal with a metric to a validated solution.

Run the copy with `fac run DIRECTORY/factory.py`.

## fac check

```text
fac check RECIPE.PY[:FLOW] [--input NAME=VALUE …]
```

Loads the recipe and calls `Flow.validate` with the inputs' names, then prints the graph as a Mermaid
flowchart on stdout and `<flow>: ok` on stderr. Without `--input`, a step that needs a run input is an
error, as it would be for `fac run`.

## fac resume

```text
fac resume [--id ID] [--budget USD] [--budget-tokens N] [--permissions safe|auto|unsafe] [--quiet]
```

`--permissions` changes the mode for the rest of the run, including a conversation that is still waiting
for you; without it the run keeps the mode it had.

Continues a run with the recipe, working directory and limits from its `launch.json`. Without `--id`,
the most recent run that is neither finished nor running. New `--budget` or `--budget-tokens` values
replace the old ones. A run started from Python has no `launch.json`: run that script again with the
same `run_id`.

## fac stop

```text
fac stop [--id ID] [--wait SECONDS]
```

Stops a running run from another terminal, as Ctrl-C in its window would: its agents are stopped,
and `fac resume` continues it. Without `--id`, the run that is running; if several are, name one.
Waits up to `--wait` seconds (default 60) for the run to let go of its journal, and exits with 1 if
it is still stopping. A run started from Python is ended by SIGTERM instead, as after a crash; it
resumes the same way.

## fac retry

```text
fac retry [STEP …] [--id ID]
fac retry 'EACH[TASK]' [--id ID]
```

Forgets how each `STEP` ended, so that `fac resume` runs it again, and everything after it. Only a step
that ended without success and that the flow went on from can be retried, such as `tasks` after it
ended `incomplete` and `help` was asked; without `STEP`, lists those. Within an `each`, tasks that
finished are replayed. Fails if the run is running or ended `done`. See
[resuming](../guides/resuming.md#run-a-step-again).

`EACH[TASK]`, such as `tasks[parser]`, names one task: it runs again on the next resume even if it
finished, with a new conversation in its own worktree, and merges again. Tasks that depend on it run
again too, and so does everything after the `each`. Quote it, since shells read brackets.

## fac list

```text
fac list runs
fac list agents [--id ID]
```

Run states: `running`, `waiting for you`, `interrupted`, or how the run ended (`done`, `failed`,
`budget`, ...). Agent states: `waiting`, `running`, `done`, `stopped`, `blocked` (a task held by a
dependency), `waiting for you`, or `interrupted`.

## fac clean

```text
fac clean [--id ID] [--yes]
```

Shows a preview of completed runs that can be removed. Add `--id` to select one run. Add `--yes` to
remove the selected run data, its registered worktrees, and local `factory/<run-id>/...` branches.
Only runs that ended `done` are eligible: interrupted, failed, blocked, and budget-stopped runs may
still be resumed. Runs with pending human reviews are skipped. This cleanup removes local run
artifacts and branches, including any unmerged work they contain.

## fac watch

```text
fac watch [AGENT] [--id ID] [--all]
```

`AGENT` is a name from `fac list agents`, or `AGENT/STAGE` for one stage of it. Without it, `fac watch`
asks which. It prints the agent's recorded activity, then follows it until it ends. `--all` opens a
terminal tab for each agent as it starts, until the run ends or Ctrl-C; it needs Ghostty on macOS.

## fac chat

```text
fac chat AGENT[/STAGE] [--id ID]
```

Opens an agent's conversation in its own tool, directory and sandbox: the latest one, or that of
`STAGE`. Fails while the agent is working. See
[resuming](../guides/resuming.md#open-an-agents-conversation).

## fac top

```text
fac top [--id ID]
```

An interactive viewer; keys are listed in [Watch a run](../guides/watching.md#browse-a-run-fac-top).
Without Textual installed it prints how to install it, and exits 1.

## fac inbox and fac review

```text
fac inbox
fac review [AGENT] [--id ID]
```

`fac inbox` prints one `fac review --id RUN AGENT` line per pending request, oldest first.
`fac review` answers the oldest pending request, of one run with `--id`, of one agent with `AGENT` (a
name or a step path). It exits 1 when nothing is waiting, or when you choose to decide later. The
choices are in [Bring people into the loop](../guides/people.md).

## fac skill

```text
fac skill [install] [--harness claude|codex|antigravity|opencode]... [--project]
```

Without `install`, prints the library's version, the packaged skill's version, and whether each tool's
installed copy is missing, current or out of date. `install` copies the skill into
`~/.claude/skills/mickro-factory` for `claude`, `~/.agents/skills/mickro-factory`, which `codex` and
`antigravity` share, or `~/.config/opencode/skills/mickro-factory` for `opencode`, replacing an older
copy; with `--project`, into the same folders of the current directory. Repeat `--harness` for more
tools. Without it, `install` updates every copy there is, or installs for `claude` when there is none.
See [Give agents skills](../guides/skills.md#the-mickro-factory-skill).

## Environment

| Variable | Meaning |
| --- | --- |
| `MICKRO_FACTORY_HOME` | Default for `--home`. |
| `MF_HARNESS` | Which harness runs the agents of a recipe that asks: `claude`, `codex`, `antigravity` or `opencode`. |
| `PAGER` | Used by `fac review` to view files (default `less`). |
