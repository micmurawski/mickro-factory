# Install

`mickro-factory` needs Python 3.11 or newer, git, and macOS or Linux.

```sh
pipx install mickro-factory      # recommended: `fac` on your PATH, in its own environment
pip install mickro-factory       # or into the current environment
```

or, for the latest unreleased changes, from a clone of the repository: `pip install -e .`.

| Extra | For |
| --- | --- |
| `tui` | `fac top`, the interactive run viewer (installs Textual): `pipx install 'mickro-factory[tui]'`. |
| `dev` | Tests and `ruff`; see [Contributing](../development/index.md). |

The package installs two equivalent commands, `fac` and `mickro-factory`. Check it:

```sh
fac --version
fac --help
```

## Agents

Agents run in the harnesses you already use. Install and sign in to the ones your recipes name, and
keep them on your `PATH`:

| Harness | Command | Sign in |
| --- | --- | --- |
| `Claude` | [Claude Code](https://claude.com/claude-code), `claude` | Run `claude` once. |
| `Codex` | [Codex CLI](https://developers.openai.com/codex), `codex` | `codex login` |
| `Antigravity` | [Antigravity CLI](https://antigravity.google/docs/cli/headless), `agy` | Run `agy` once. |
| `OpenCode` | [OpenCode](https://opencode.ai), `opencode` | `opencode auth login`, or the provider of your choice. |

See [Use Codex, Antigravity and OpenCode](../guides/other-agents.md) for what differs between them.

## Trust the factory's folder

Claude Code asks whether you trust a folder the first time it opens there. Answer once for everything
the factory does, so agents never stop at that prompt:

```sh
mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude
```

Choose "Yes", then type `/exit`.

## The skill for coding agents

`mickro-factory` ships a skill that teaches Claude Code, Codex, Antigravity or OpenCode to install `fac` and
to write, check and run recipes. Install it to ask your agent to "write a recipe that...":

```sh
fac skill install                       # for Claude Code, in ~/.claude/skills; later, updates every copy
fac skill install --harness codex       # for Codex and Antigravity, which both read ~/.agents/skills
fac skill install --harness opencode    # for OpenCode, in ~/.config/opencode/skills
fac skill install --project             # in this project, to share it (./.claude/skills or ./.agents/skills)
fac skill                               # which versions are installed, and whether they are out of date
```

The skill is versioned with the library. After you upgrade `mickro-factory`, `fac skill` reports the
installed copies that are out of date, and `fac skill install` replaces them. See
[Give agents skills](../guides/skills.md#the-mickro-factory-skill).

## Sandboxes

Nothing more is needed to run agents on your machine. To confine them, install Docker, Podman or
bubblewrap, or use Seatbelt on macOS; see [Run agents in a sandbox](../guides/sandboxes.md).
