# Files and directories

Everything a run keeps is under its home: `--home`, else `$MICKRO_FACTORY_HOME`, else
`~/.mickro-factory`. That includes prompts and agent output, which can contain private data; run
directories are created readable by you only.

```text
~/.mickro-factory/
└── runs/
    └── <run-id>/
        ├── journal.jsonl       the run's history: what started and ended, conversations, costs
        ├── status.json         the current state, for fac list, watch and top
        ├── activity.jsonl      what every agent and check did, for fac watch and top
        ├── plans/
        │   ├── <each>.json     the tasks each `each` was given
        │   └── <each>/         live `tasks.md` index and `task-<id>.md` progress files
        ├── chats/              how fac chat opens each conversation
        ├── launch.json         how fac resume starts the run again (runs started with fac run)
        ├── artifacts/          snapshots of the outputs steps wrote
        ├── reviews/            requests for a person, and their answers
        ├── homes/              a home directory per conversation, in sandboxes and for Codex, agy and OpenCode
        ├── worktrees/
        │   ├── main/           the run's integration worktree, on factory/<run-id>/main
        │   └── <task>/         one worktree per task of `each`
        ├── run.lock            held by the process running the run
        └── agents.lock         held by every agent process of the run
```

Nothing is deleted automatically. Worktrees and branches are kept until you remove them.

## journal.jsonl

One JSON object per line, appended and synced as things happen, each with `kind` and `time`:

| `kind` | Records |
| --- | --- |
| `run_start` | `flow`, `shape` (a digest of the graph), `inputs`, `source` (the workspace), `isolate`, `base` (the commit it started from) |
| `step_start` | `path`, `cause` |
| `session` | `path`, `cause`, `id`: the conversation a step uses, saved before the agent starts |
| `cost` | `path`, `usd`, `tokens`, `priced` |
| `step_end` | `path`, `cause`, `outcome` |
| `run_end` | `status`, `feedback` |

A step's `path` names where it ran, such as `tasks[a]/code+tests/code#2`: units by name, `[id]` for a
task, `#n` for a loop round and `~n` for a later visit by a route. `cause` is the id of the outcome that
led to it. Resuming replays `step_end` records with the same path and cause. A crash can leave a torn
last line, which is dropped.

## status.json and plans/

`status.json` is rewritten while the run goes on: the run's id, flow, process id, whether it is active,
spending and limits, its result, and every step and task with its state, stage, round, time, cost and
what it waits for. `plans/` holds, once per `each`, the tasks it was given, so `status.json` stays
small. `plans/<each>/` shows the same for people: `tasks.md` and a `task-<id>.md` per task, with their
state, the progress agents reported and their session ids. See
[progress of each task](../guides/tasks.md#progress-of-each-task).

## activity.jsonl

One entry per line: `time`, `agent` (a step, or a task's id), `stage`, `path`, `kind` and `text`.
`kind` is `start`, `prompt`, `text`, `tool`, `result`, `output`, `note` or `end`. Entries are cut at
4000 characters.

## artifacts/

When a step's output is verified, the file is copied to `artifacts/<step path>-<hash>/<file>`. Later steps
read these snapshots, so later edits in the workspace cannot change what was reviewed. Agents can read
this directory in every sandbox.

## reviews/

One `<step path>-<hash>.request` per request for a person (JSON: the run, step, instructions, files, the
commands to chat), with `.decision` once answered, `.started` once an interactive conversation began,
and `.pid` for the window showing it. `fac inbox` lists the requests without a decision.

## Branches

| Branch | Holds |
| --- | --- |
| `factory/<run-id>/main` | The run's result, in `worktrees/main`. |
| `factory/<run-id>/<each>-<task>-<hash>` | One task's work, in `worktrees/<each>-<task>-<hash>`. |

The factory commits on these branches with messages like `factory: before tasks`,
`factory: tasks[a]/...` and `factory: finish <run-id>`. Your own branch and checkout are not changed.

Use `fac clean` to preview successful runs eligible for cleanup, then `fac clean --yes` to remove
their run data, registered worktrees, and local branches. Use `fac clean --id RUN --yes` to remove one
run. Runs that did not end `done` remain available for resuming. Cleanup deletes unmerged work on the
run's local branches.

## Elsewhere

| Path | Written by |
| --- | --- |
| `~/.claude/skills/mickro-factory/` | `fac skill install` |
| `~/.agents/skills/mickro-factory/` | `fac skill install --harness codex` or `antigravity` |
| `./.claude/skills/`, `./.agents/skills/` | the same with `--project` |
