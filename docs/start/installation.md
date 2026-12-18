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

See [Use Codex and Antigravity](../guides/other-agents.md) for what differs between them.

## Trust the factory's folder

Claude Code asks whether you trust a folder the first time it opens there. Answer once for everything
the factory does, so agents never stop at that prompt:

```sh
mkdir -p ~/.mickro-factory && cd ~/.mickro-factory && claude
```

Choose "Yes", then type `/exit`.

## The skill for Claude Code

`mickro-factory` ships a Claude Code skill that knows how to install `fac` and write, check and run
recipes. Install it to ask Claude Code to "write a recipe that...":

```sh
fac skill install              # into ~/.claude/skills/mickro-factory
fac skill install --project    # into this project's .claude/skills/mickro-factory
fac skill                      # which version is installed, and whether it is out of date
```

The skill is versioned with the library. After you upgrade `mickro-factory`, `fac skill` reports the
installed copy as out of date, and `fac skill install` replaces it. See
[Give agents skills](../guides/skills.md#the-mickro-factory-skill).

## Sandboxes

Nothing more is needed to run agents on your machine. To confine them, install Docker, Podman or
bubblewrap, or use Seatbelt on macOS; see [Run agents in a sandbox](../guides/sandboxes.md).
