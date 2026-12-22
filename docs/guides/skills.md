# Give agents skills

Skills are instructions and files an agent loads when they apply. Two kinds matter here: skills your
factory's agents use while they work, and the `mickro-factory` skill, which teaches Claude Code,
Codex or Antigravity to write recipes for you.

## Skills for your agents

A Claude Code plugin is a directory of skills (and more). Load it into a step's agent, name the skills
it should use, and allow the `Skill` tool:

```python
from mickro_factory import Claude, Flow, Step

tdd = Claude(plugins=["path/to/plugin"], skills=["sdlc:tdd"], allowed_tools=["Skill", "Bash(pytest *)"])
Code = Step("code", tdd, "Implement the task, test first.")

factory = Flow(Code)
```

- `plugins` are directories, passed to Claude Code as `--plugin-dir`. Nothing is installed on your
  machine, and other agents don't see them.
- `skills` are names Claude can find: a plugin's skills as `plugin:skill`, or skills you installed
  yourself. They are added to the system prompt as "Use these skills when they apply: ...".
- `hooks` takes Claude Code hook settings for this agent only, passed with `--settings`.

Give one agent one skill. An agent that is told about four skills uses none of them well; the
[starters](../guides/sdlc.md) give each of their agents the one skill its job needs, and a step that
needs two has two steps.

OpenCode has skills of its own: it reads `.opencode/skills`, and `.claude/skills` and `.agents/skills`
too. Point it at a directory of skills with `OpenCode(skills=["path/to/skills"])`, and the agent loads
the ones that apply.

The SDLC starter's [`plugin/`](../../src/mickro_factory/starters/sdlc/plugin) is a complete plugin; see
[The SDLC recipe](sdlc.md). In a container, mount the plugin with `Docker(..., read_only=[PLUGIN])`, or
put skills into a home directory that you pass as `home=` (it is copied into each conversation's
home).

## The mickro-factory skill

`mickro-factory` ships a skill that covers installing `fac`, authoring a recipe for a
project, the building blocks, the rules that catch most mistakes, checking with `fac check`, and
running, watching and resuming.

```sh
fac skill install                       # for Claude Code, in ~/.claude/skills; later, updates every copy
fac skill install --harness codex       # for Codex and Antigravity, which both read ~/.agents/skills
fac skill install --harness opencode    # for OpenCode, in ~/.config/opencode/skills
fac skill install --project             # in this project, to share it (./.claude/skills or ./.agents/skills)
fac skill                               # which versions are installed, and whether they are out of date
```

| `--harness` | Yours | With `--project` |
| --- | --- | --- |
| `claude` | `~/.claude/skills/` | `./.claude/skills/` |
| `codex`, `antigravity` | `~/.agents/skills/` | `./.agents/skills/` |
| `opencode` | `~/.config/opencode/skills/` | `./.opencode/skills/` |

Repeat `--harness` for more than one. Without it, `install` updates every copy it finds, or installs for
Claude Code when there is none. Antigravity reads `~/.agents/skills` from version 1.5.16. OpenCode reads
`~/.claude/skills` and `~/.agents/skills` as well, so a copy installed for another tool is found by
OpenCode too.

```text
mickro-factory 0.3.0, skill 0.3.0
claude: Installed: 0.2.1 in /home/you/.claude/skills/mickro-factory, out of date. Update it with: fac skill install --harness claude
codex and antigravity: Not installed in /home/you/.agents/skills/mickro-factory. Install it with: fac skill install --harness codex
```

Then ask your agent to "set up a factory for this project". It reads the project, asks what it
can't find out (check commands, where you approve, deployment), starts from the
[SDLC starter](sdlc.md) with `fac new` (or the [research starter](research.md) for research), cuts or extends it to fit, checks it with `fac check`, and
tells you how to run it. It doesn't start runs itself unless you ask, because runs cost money. For a
one- or two-step factory it writes the recipe directly.

### Versions

The skill is versioned with the library: its `SKILL.md` front matter has `metadata.version`, always
the version of the package it came with. `fac skill` compares the installed copy with it and says
when it is out of date; `fac skill install` replaces the whole directory with the packaged one,
reporting the change (`0.2.1 -> 0.3.0`). The skill also tells the agent to compare its version with
`fac --version`.

`fac skill install` only replaces a directory that holds this skill (its `SKILL.md` says
`name: mickro-factory`). Anything else in that place is left alone, with an error.
