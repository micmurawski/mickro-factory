# Give agents skills

Skills are instructions and files an agent loads when they apply. Two kinds matter here: skills your
factory's agents use while they work, and the `mickro-factory` skill, which teaches Claude Code to
write recipes for you.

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

The SDLC starter's [`plugin/`](../../src/mickro_factory/starters/sdlc/plugin) is a complete plugin; see
[The SDLC recipe](sdlc.md). In a container, mount the plugin with `Docker(..., read_only=[PLUGIN])`, or
put skills into a home directory that you pass as `home=` (it is copied into each conversation's
home).

## The mickro-factory skill

`mickro-factory` ships a Claude Code skill that covers installing `fac`, authoring a recipe for a
project, the building blocks, the rules that catch most mistakes, checking with `fac check`, and
running, watching and resuming.

```sh
fac skill install              # into ~/.claude/skills/mickro-factory
fac skill install --project    # into ./.claude/skills/mickro-factory, to share it with a project
fac skill                      # show the library's and the skill's versions, and the installed one
```

```text
mickro-factory 0.3.0, skill 0.3.0
Installed: 0.2.1 in /home/you/.claude/skills/mickro-factory
```

Then ask Claude Code to "set up a factory for this project". It reads the project, asks what it
can't find out (check commands, where you approve, deployment), starts from the
[SDLC starter](sdlc.md) with `fac new` (or the [research starter](research.md) for research), cuts or extends it to fit, checks it with `fac check`, and
tells you how to run it. It doesn't start runs itself unless you ask, because runs cost money. For a
one- or two-step factory it writes the recipe directly.

### Versions

The skill is versioned with the library: its `SKILL.md` front matter has `metadata.version`, always
the version of the package it came with. `fac skill` compares the installed copy with it and says
when it is out of date; `fac skill install` replaces the whole directory with the packaged one,
reporting the change (`0.2.1 -> 0.3.0`). The skill also tells Claude to compare its version with
`fac --version`.

`fac skill install` only replaces a directory that holds this skill (its `SKILL.md` says
`name: mickro-factory`). Anything else in that place is left alone, with an error.
