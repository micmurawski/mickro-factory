# The SDLC with GitHub review in the loop

The [SDLC starter](sdlc/README.md) for a team: every stage is a pull request that your team mates comment on,
push to and approve. Nothing is approved on your machine.

```sh
fac run factory/factory.py --id shop --budget 50
```

It needs the GitHub CLI, logged in (`gh auth login`), and a remote named `origin`. It calls the agents
many times, so keep a budget.

| Stage | What happens | The team reviews |
| --- | --- | --- |
| spec | an agent interviews you, writes the spec, and a fresh agent reviews it | `REQUIREMENTS.md`, `SPEC.md` |
| plan | the spec is split into tasks, checked by an analyst | `tasks/` |
| tasks | each task is coded test first, checked and reviewed by an agent | one pull request per task |
| harden | the whole change is checked, verified and reviewed | fixes, `CHANGELOG.md`, `README.md` |
| release | a release plan | `RELEASE.md` |
| deploy, monitor | placeholders for your environment | |

If a task does not land, the factory asks you for help in a terminal window.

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

The agents that review are told that what people asked for comes before the spec and the task.

## Make it yours

- `sdlc/`: the commands, prompts, skills and placeholders, as in the SDLC starter.
- `pull_requests.py`: the branch to merge into, how to merge, whom to ask for review, and how long to wait.
- `factory.py`: which stages are pull requests. To approve one locally instead, use `* Human(...)` as
  `sdlc/factory.py` does.

The agents run in the harness `HARNESS` names, in `sdlc/factory.py`: `claude`, `codex`, `antigravity` or
`opencode`. See the [SDLC starter](sdlc/README.md).
