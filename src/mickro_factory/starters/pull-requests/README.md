# One pull request per task

You say what to build and approve the split into tasks. Each task gets its own branch and pull request, which
people discuss and approve on GitHub; a task that depends on another starts once that one is merged.

```sh
fac run factory/factory.py --id shop --budget 20
```

It needs the GitHub CLI, logged in (`gh auth login`), and a remote named `origin`. It calls the agents
many times, so keep a budget.

## Working with the agents

| On the pull request | The factory |
| --- | --- |
| a comment, or a review with text | changes the work or explains why not, and answers it |
| a pushed commit | keeps it, and makes the rest agree with it |
| a failed check, or a conflict | sends it to the agent to fix |
| an approval of the latest commit, with nothing left to answer | merges, once GitHub allows it |
| closing it | stops that stage |

- Only comments of owners, members and collaborators count (`TRUSTED`), and only approvals of people who
  can write to the repository. A new commit needs a new approval.
- GitHub does not let you approve your own pull requests. When `gh` is logged in as you, comment `/approve`,
  or log it in with a separate account for the factory.
- After each push the `wait` step gives people `WAIT` seconds (5 minutes) to finish their comments; then the
  factory looks every `POLL` seconds. Neither calls a model.
- `fac run` must keep running to react to comments. `fac stop` and `fac resume` work while it waits.
- Agents have no access to GitHub: the recipe pushes, answers and merges, not the agent.

## Make it yours

- `factory.py`: `TESTS`, `COMMANDS`, `HARNESS` (the tool that runs the agents: `claude`, `codex`,
  `antigravity` or `opencode`), the prompts, and `Release`, a placeholder.
- `pull_requests.py`: the branch to merge into, how to merge, whom to ask for review, and how long to wait.
  Its `land(work, "name")` puts any `Step` or loop through a pull request, in any factory. One step in `work`
  needs `outputs={"proposal": PROPOSAL}` and `PROPOSE` in its prompt.
