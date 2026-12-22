# Watch a run

A run publishes what it does as files in its directory (`status.json`, `activity.jsonl`, `plans/`).
Every command on this page only reads them, so you can watch from any terminal, while the run goes on
or after it ended, without affecting it.

## The progress display

`fac run` and `fac resume` show the run on stderr: a permanent log of what started and ended, with the
current state of every step and task redrawn below it.

```text
10:13:36  ▶ plan   started
10:13:36  ✓ plan   done  0:00
10:13:36  ▶ tasks  started
10:13:36  ✓ a      merged in round 1  0:00  1.0k tok
10:13:36  ✓ b      merged in round 1  0:00  1.0k tok
10:13:36  ✓ tasks  done  0:00
✓ done  0:00  2.0k tok
done  factory/demo/main
```

Each line has the step or task, its round, its time and its cost, such as `$0.42 · 152k tok` (see
[budgets](budgets.md)). Tasks are listed after the tasks they need, with what they still wait for.
Without an interactive terminal only the log is printed; `--quiet` hides the display, though requests
for a person are still printed. The last line on stdout is the run's status, and its branch (or
workspace).

## Runs and agents

```sh
fac list runs                # every run, most recently active first
fac list agents --id shop    # every step and task of a run
```

```text
ID     FLOW   STATE   STARTED        COST
demo   demo   done    18 Dec 10:13   2.0k tok

AGENT   STATE   STAGE                 ROUND   TIME   COST
plan    done    tasks.json, 2 tasks           0:00
tasks   done    done                          0:00
  a     done    merged                1/5     0:00   1.0k tok
  b     done    merged                1/5     0:00   1.0k tok
```

A run's state is `running`, `waiting for you`, `interrupted` (its process is gone; see
[resuming](resuming.md)), or how it ended: `done`, `failed`, `budget`, and so on. Without `--id`,
commands use the most recently active run.

## Follow one agent

```sh
fac watch --id shop code          # everything `code` did, then what it does until it ends
fac watch --id shop a/review      # only one stage of task `a`
fac watch --id shop               # choose from a list
fac watch --id shop --all         # a terminal tab for every agent as it starts
```

`fac watch` prints the agent's history, round by round: its prompt (`»`), what it said (`●`), its tool
calls (`▸`) and their results (`⎿`), command output, notes (`◆`), and how each stage ended. Long
prompts and results are shortened. It ends when the agent does.

An agent's name is a step's name, or a task's id inside `each`; `fac list agents` lists them.
`--all` needs a supported terminal app (Ghostty on macOS); tabs close when their agent ends.

## Browse a run: fac top

`fac top` is an interactive viewer for a running or finished run. It needs the `tui` extra:
`pip install 'mickro-factory[tui]'`.

```sh
fac top --id shop
```

It lists every step and task with its stages, round, time, cost and what it is doing now. Pick a task
to see its goal, acceptance criteria with those its agent reports as met, the progress it reported,
what it needs and what needs it, every round of each stage with how it ended, its session ids, and its
agent's activity. Press Enter to read its whole session, with prompts and results in full.

To copy text, drag over it with the mouse and press `y` (or Ctrl-C). Without a selection, `y` copies
the whole session. It uses `pbcopy`, `wl-copy`, `xclip` or `xsel`, and asks the terminal as well, which
is what works over SSH.

| Key | Does |
| --- | --- |
| `j` / `k`, arrows | Move, or scroll in a session. |
| `o`, Enter | Open the selected agent's session; Esc goes back. |
| `y` | Copy the selected text, or the whole session. |
| `n` | The next task that needs you: one asking for a person, failed or blocked. |
| `f` | Filter: all, active, needs attention, done. |
| `w` | Follow the selected agent with `fac watch`. |
| `r` | Answer the selected agent's request with `fac review`. |
| `c` | Open its conversation with `fac chat`, when it is not working. |
| `T` | Run the selected task again on the next resume, finished or not, with `fac retry` (press twice). |
| `R` | Resume the run with `fac resume`: in a new window where `fac` can open one (Ghostty), else here. |
| `q` | Quit. |

`T` and `R` are the only keys that change the run. `T` needs the run stopped (Ctrl-C in its
window); after it, `R` continues the run with the task to run again.

## From Python

`factory.run(progress=False)` turns the display off; requests for a person are still printed. The same
files are written, so `fac watch` and `fac top` work for runs started from Python too.
