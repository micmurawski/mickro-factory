# A complete SDLC

From an interview to reviewed, merged code, with you approving at each stage.

```sh
fac run factory/factory.py --id shop --budget 30
```

`fac new` copies this folder into your project as `factory/`; run the command above from the
project's root. It calls the agents many times, so keep a budget.

| Stage | What happens | You | Writes |
| --- | --- | --- | --- |
| interview | an agent asks you questions in rounds | answer | `REQUIREMENTS.md` |
| spec | written, then read by a fresh reviewer | approve | `SPEC.md` |
| plan | split into tasks, checked by an analyst | approve | `tasks/` (`tasks.md`, `task-*.md`) |
| tasks | each task coded test first, checked, reviewed and merged, in its own worktree | help if one fails | code |
| harden | the whole change: checks and a review that verifies them | | |
| pull request | description and changelog | approve | `PR.md`, `CHANGELOG.md` |
| release | a release plan | fill in the TODOs | `RELEASE.md` |
| deploy, monitor | placeholders for your environment | | |

## What's here

```
factory.py     the recipe: the steps and how they connect
prompts/       one Markdown file per step: prompts/spec.md is the spec step's prompt
plugin/        the skills the agents use, as a Claude Code plugin
```

The recipe reads its prompts with `Prompts("prompts")`, so `prompts.spec_review` is
`prompts/spec-review.md`. Edit a prompt as a document; the recipe stays the same.

## Make it yours

At the top of `factory.py`:

- `TESTS` and `LINT` are the commands that judge the work, in each task and on the whole change.
- `COMMANDS` are what builders may run, besides reading and editing files.
- `HARNESS` is the tool that runs the agents: `claude`, `codex`, `antigravity` or `opencode`. The
  `MF_HARNESS` environment variable says it too, so you can change it without touching the recipe.
- `Deploy` and `Monitor` are `Pass` placeholders. Replace each with a `Step`, a `Check` or a
  nested `Flow`, and the rest of the line stays the same.

## Skills

Each agent gets one skill, the one its job needs, and may not use the others: an agent told about
four skills uses none of them well.

Claude Code loads the skills in `plugin/` with `--plugin-dir`, so nothing is installed on your
machine. With Docker, mount the plugin too: `Docker(..., read_only=[PLUGIN])`: OpenCode reads the
skills from the same directory, so it needs the plugin there as well. The other harnesses have no
plugin: they get the skill's text in the agent's prompt instead.

| Skill | Used by | Author |
| --- | --- | --- |
| `grilling` | interview | Matt Pocock |
| `codebase-design` | plan | Matt Pocock |
| `tdd` | code | Matt Pocock |
| `diagnosing-bugs` | harden | Matt Pocock |
| `code-review` | task review | Matt Pocock |
| `verification-before-completion` | branch review | Jesse Vincent (superpowers) |
| `pr` | pull request | Matt Pocock |
| `shipping-and-launch` | release plan | Addy Osmani |

[`plugin/SOURCES.md`](plugin/SOURCES.md) lists the exact sources and their MIT licenses.

## Credits

The prompts are written for this recipe, after ideas from these MIT-licensed collections:
[Matt Pocock's skills](https://github.com/mattpocock/skills) (grilling, to-spec, to-tickets, tdd,
code-review, pr), [Jesse Vincent's superpowers](https://github.com/obra/superpowers) (brainstorming,
writing-plans, the implementer and reviewer prompts), [GitHub Spec Kit](https://github.com/github/spec-kit)
(clarify, analyze), and [Addy Osmani's agent-skills](https://github.com/addyosmani/agent-skills) (task
sizing, shipping and launch).
