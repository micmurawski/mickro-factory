# Sandboxes

A sandbox wraps each command the factory starts for an agent turn, a check, or a merge's `verify`.
Set one on the flow being run (`Flow(..., sandbox=)` or `factory.run(sandbox=)`) and override it per
`Step`, `Check` or `Merge` with `sandbox=`. A `Check` with a Python function runs in the factory's own
process and cannot have one.

For when to use which, see [Run agents in a sandbox](../guides/sandboxes.md).

## What each one confines

| | `Host` | `Docker`, `Podman` | `Seatbelt` | `Bubblewrap` |
| --- | --- | --- | --- | --- |
| Platform | any | the engine's | macOS | Linux |
| Programs | yours | the image's | yours | yours |
| Writable | everything you can write | workspace, conversation home | workspace, conversation home, `writable` | workspace, conversation home, `writable` |
| Readable | everything | only what is mounted | all but `hide` (your home); programs on `PATH` stay readable, credentials don't | as Seatbelt; hidden directories are empty |
| Repository history (`.git`) | writable | read-only | read-only | read-only |
| Network | open | `network`; `checks_network` for checks | `True`, `False`, or HTTPS hosts | `True` or `False` |
| HOME | yours | `/home/agent`, the conversation's home | the conversation's home | the conversation's home |
| Credentials | yours | `env_file`, agents only | `env_file`, agents only | `env_file`, agents only |
| Environment | yours | `HOME`, `TERM`, `env` | `PATH`, locale, user and shell, `HOME`, `TMPDIR`, `env` | as Seatbelt |

In every sandbox but `Host`, the run's artifacts directory and the repository's shared git directory
are mounted read-only, and `GIT_OPTIONAL_LOCKS=0` is set.

## Docker and Podman

```python
Docker(image, env_file=None, env={}, home=None, read_only=(), network="bridge", memory="4g",
       cpus=None, extra_args=(), checks_network=None)
Podman(...)   # the same options
```

| Option | Meaning |
| --- | --- |
| `image` | A local image with the harness and your project's tools. It is never pulled. |
| `env_file` | Credentials in `--env-file` format, given to agents but not to checks. |
| `env` | More environment variables. |
| `home` | A directory copied into each new conversation's home, e.g. with `.claude/skills`. |
| `read_only` | Extra host paths to mount read-only, such as plugin directories. |
| `network` | `"bridge"`, `"none"`, or the name of a network you control. |
| `checks_network` | A different network for checks and `verify`, e.g. `"none"`. Agents need one to reach their API. |
| `memory`, `cpus` | Limits per container. |
| `extra_args` | More `docker run` options. |

Each command runs as `docker run --rm --init --pull=never` with all capabilities dropped,
`no-new-privileges`, a limit of 1024 processes, your user and group id (Podman: `--userns=keep-id`),
and the label `mickro-factory.run=<run>` so containers of a crashed run are removed when the next
attempt starts. Paths containing a comma or quote cannot be mounted. Git inside is told to trust the
mounted repository (`safe.directory`).

Before the run, the image is started once with `--network=none` to check that it exists.

## Seatbelt and Bubblewrap

```python
Seatbelt(env_file=None, env={}, home=None, read_only=(), network=True, writable=(), readable=(), hide=("~",))
Bubblewrap(...)   # the same options; network is True or False
```

| Option | Meaning |
| --- | --- |
| `env_file` | Credentials in `--env-file` format, given to agents but not to checks. |
| `env` | More environment variables. Nothing else is inherited but `PATH`, locale, user and shell. |
| `home` | A directory copied into each new conversation's home. |
| `read_only` | Extra paths to expose read-only. |
| `network` | `True` for any host, `False` for none, or (Seatbelt only) the hosts HTTPS may reach. |
| `writable` | Extra paths that may be changed, such as a shared package cache. |
| `readable` | Extra paths to expose inside hidden directories. |
| `hide` | Directories that cannot be read, apart from the room and the programs on `PATH`. |

These credentials stay hidden even inside a readable program directory: `~/.ssh`, `~/.aws`, `~/.azure`,
`~/.gnupg`, `~/.kube`, `~/.docker`, `~/.netrc`, `~/.npmrc`, `~/.pypirc`, `~/.git-credentials`,
`~/.config/gh`, `~/.config/gcloud`, `~/.cargo/credentials`, `~/.claude`, `~/.claude.json` and
`~/Library/Keychains`.

**Seatbelt** runs `/usr/bin/sandbox-exec` with a generated profile. It also denies Apple Events,
`open`, other processes' signals, mounting, most system services and the Docker socket, and typing
into the person's terminal. With a list of hosts, each command gets its own HTTPS proxy on localhost,
and may connect nowhere else. A host may be `*.example.com` for subdomains, or `example.com:8443` for
another port. macOS does not allow a sandbox inside a sandbox, so turn off an agent's own command
sandbox.

**Bubblewrap** runs `bwrap --die-with-parent --unshare-all` (with `--share-net` when the network is
open) over a read-only root, with a private `/dev`, `/proc` and `/tmp`, your user's runtime directory
emptied, and the Docker socket replaced by `/dev/null`. Unattended commands get a new session, so they
cannot type into a terminal.

Before the run, a test command checks that the sandbox can be created here.

## The Sandbox protocol

A sandbox is any object with:

```python
class Sandbox(Protocol):
    async def check(self) -> None: ...      # raise SandboxError if it cannot work; called before a run
    def wrap(self, command, room, *, name, agent, interactive=False, env=None) -> list[str]: ...
    def stop(self, name) -> list[str] | None: ...   # a command that ends what started under name
    async def stop_run(self, run) -> None: ...      # end what a crashed run left behind
```

`wrap` returns the command that runs `command` inside. `room` says what the command may see: the
`workspace`, the conversation's `home`, and `read_only` paths, all at the same paths inside and out.
Only `agent=True` commands should receive credentials. `env` holds variables the command needs, such as
`OPENCODE_CONFIG`; it is passed only when a harness has some. The built-in sandboxes derive from
`mickro_factory.sandbox.Isolated`, which turns a room into a `Spec` of mounts and environment, so a new
backend only translates a `Spec` into a command line in `build()`.
