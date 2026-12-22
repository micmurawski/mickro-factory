# Run agents in a sandbox

By default agents run on your machine with the permissions you give them, such as Claude's
`allowed_tools`. A sandbox confines each agent turn and each check command instead.

```python
from mickro_factory import Claude, Docker, Flow, Step

box = Docker("mickro-factory", env_file="~/.config/factory.env")
Code = Step("code", Claude(), "Implement the TODOs in app.py.")

factory = Flow(Code, sandbox=box)
```

Give a sandbox to the flow being run (`Flow(..., sandbox=)`, or `factory.run(sandbox=)`), and override
it for a single `Step`, `Check` or `Merge` with their own `sandbox=`. Every sandbox is checked before
the run starts, and a missing tool, image or file stops it with a `SandboxError`.

## Choose one

| Sandbox | Runs on | Files it can change | Network | Setup |
| --- | --- | --- | --- | --- |
| `Host()` (default) | anywhere | anything you can | open | none |
| `Docker(image)` | macOS, Linux | the workspace and its own home; sees nothing else | open, `"none"`, or a network you control | Docker, an image, a token |
| `Podman(image)` | Linux; macOS with `podman machine` | as Docker | as Docker | Podman, an image, a token |
| `Seatbelt()` | macOS | the workspace and its own home; your home folder is hidden | open, none, or a list of HTTPS hosts | nothing to install, a token |
| `Bubblewrap()` | Linux | the workspace and its own home; your home folder is hidden | open or none | the `bubblewrap` package, a token |

Containers use the tools in their image. `Seatbelt` and `Bubblewrap` use the programs installed on
your machine and start almost instantly. A container is a stronger wall: `Seatbelt` and `Bubblewrap`
share your kernel and, if the network is open, your network.

## What every sandbox does

In every sandbox but `Host`:

- **The repository's history is read-only.** Agents leave their changes uncommitted, and the factory
  commits them. Agents are told so in their prompt.
- **Each conversation has a home of its own**, kept for as long as the conversation can be resumed.
  Your own logins aren't visible inside.
- **Only agents get credentials.** The `env_file` is given to agent turns, never to checks, so your
  tests cannot read the token.
- **Inputs are readable.** The run's artifacts directory is mounted read-only, so agents can read the
  files they are given.

## Credentials

Because the sandbox hides your own Claude login, give agents a token. Get one once and save it in a
private file:

```sh
claude setup-token        # save it as CLAUDE_CODE_OAUTH_TOKEN=... in ~/.config/factory.env
chmod 600 ~/.config/factory.env
```

The file has the `docker --env-file` format, one `NAME=value` per line, for every sandbox. For Codex it
holds its login, such as `CODEX_API_KEY=...`.

## Docker and Podman

Build the image from [`docker/`](../../docker/Dockerfile), which has Claude Code, Python, pytest and
git. Add your project's own tools to it.

```sh
docker build -t mickro-factory docker
```

Each agent turn and each check then runs in its own short-lived container. It sees the workspace, the
run's artifacts, the repository's history read-only, and nothing else. Containers drop all
capabilities, have a process limit and 4 GB of memory by default, and are removed when the turn ends,
or when the next attempt starts after a crash.

Containers still have network access, so an agent could send your code elsewhere. Review merged code
before you run it on your machine. Your tests rarely need the network; take it away from them only:

```python
box = Docker("mickro-factory", env_file="~/.config/factory.env", checks_network="none")
```

`Podman("mickro-factory", ...)` takes the same options. Build the image with `podman build`; files that
agents write stay yours (`--userns=keep-id`).

To give agents skills or settings, prepare a home directory and pass `home=`: it is copied into each
new conversation's home. Plugin directories outside the workspace need `read_only=[...]`.

## Seatbelt (macOS)

macOS's built-in sandbox, which Claude Code itself uses for its commands. Agents can change only the
workspace and their own home, can't read your home folder apart from the programs on your `PATH`, and
can't signal other programs, control other apps or reach the Docker socket. Credentials such as
`~/.ssh`, `~/.aws` and `~/.claude` stay hidden even inside a program's directory.

```python
from mickro_factory import Seatbelt

box = Seatbelt(
    env_file="~/.config/factory.env",
    network=["api.anthropic.com"],  # True (default), False, or the hosts HTTPS may reach
    env={"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
)
```

With a list of hosts, each command gets its own HTTPS proxy, and the sandbox lets it connect to nothing
else: not other hosts, not services on your machine, not even DNS. Programs must honour `HTTPS_PROXY`,
as Claude Code, git, curl, pip and npm do. Add your package registries, such as `"pypi.org"` and
`"files.pythonhosted.org"`, if your checks install packages. `*.example.com` allows subdomains and
`example.com:8443` another port.

macOS doesn't let a sandboxed program start a sandbox of its own, so turn off an agent's own command
sandbox inside `Seatbelt`: Claude Code's is off unless you enable it; give Codex
`sandbox="danger-full-access"`.

## Bubblewrap (Linux)

The same on Linux, with [bubblewrap](https://github.com/containers/bubblewrap)
(`apt install bubblewrap`): the file system is read-only except the workspace and the agent's home,
your home folder is empty, and processes are private to the sandbox.

```python
from mickro_factory import Bubblewrap

box = Bubblewrap(env_file="~/.config/factory.env", network=True)  # or False
```

A list of hosts isn't supported here yet; use `Seatbelt` or a container network you control.

## More options

`Seatbelt` and `Bubblewrap` share these: `writable=[...]` for a shared cache, `readable=[...]` for
files in your home folder that the agent needs, `hide=[...]` for the folders to hide (`["~"]` by
default), and `home=` and `read_only=` as for Docker. Every option is in the
[sandbox reference](../reference/sandboxes.md).

## Other agents in a sandbox

- **Codex** must be installed in the image (`npm install -g @openai/codex`), with its login in the
  `env_file`. Codex's own sandbox may not work inside a container; the container is the sandbox then,
  so use `Codex(sandbox="danger-full-access")`.
- **Antigravity** has no documented way to log in from a file or variable, except Google Cloud
  credentials. The image in `docker/` has only Claude Code.
- **OpenCode** must be installed in the image, with its login in the `env_file`. A turn runs on a
  private server, so the image needs what that server needs, and the workspace must be writable.
