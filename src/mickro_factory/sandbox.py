"""Where a step's processes run: directly on this machine, in a throwaway container, or in an OS sandbox.

Every sandbox but Host derives from Isolated, which turns a Room into a Spec: what to mount
where, which of it is read-only, the environment, and the credentials that only agents get.
A backend then only translates a Spec into a command line, in build().
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol
from uuid import uuid4

from .process import Completed, Leash, OnLine, run_process


class SandboxError(RuntimeError):
    """The sandbox cannot be used as configured."""


@dataclass(frozen=True)
class Room:
    """What one process may see. Paths are the same inside and outside the sandbox."""

    run: str
    workspace: Path
    home: Path  # private to one conversation, and kept for resuming it
    read_only: tuple[Path, ...] = ()


class Sandbox(Protocol):
    async def check(self) -> None:
        """Raise SandboxError if it cannot work. Called before a run starts."""
        ...

    def wrap(
        self,
        command: Sequence[str],
        room: Room,
        *,
        name: str,
        agent: bool,
        interactive: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> list[str]:
        """The command that runs `command` inside. Only agents receive credentials."""
        ...

    def stop(self, name: str) -> list[str] | None:
        """A command that ends everything started under `name`, if killing the process is not enough."""
        ...

    async def stop_run(self, run: str) -> None:
        """End unattended processes left behind by a crashed run."""
        ...


@dataclass(frozen=True)
class Host:
    """No isolation."""

    BUILDS_ENV: ClassVar[bool] = False  # the command keeps the environment of this process

    async def check(self) -> None:
        pass

    def wrap(self, command, room, *, name, agent, interactive=False, env=None):
        return list(command)

    def stop(self, name):
        return None

    async def stop_run(self, run):
        pass


@dataclass(frozen=True)
class Mount:
    source: Path
    target: Path
    read_only: bool = False


@dataclass(frozen=True)
class Spec:
    """One command to confine, independent of the tool that confines it."""

    command: tuple[str, ...]
    name: str
    run: str  # label of the run, for finding what a crashed run left behind
    workdir: Path
    home: Path  # HOME as the command sees it
    mounts: tuple[Mount, ...]  # writable ones first; a later read-only one may lie inside them
    env: Mapping[str, str]
    env_file: Path | None  # credentials: only agents get them
    agent: bool
    interactive: bool

    def writable(self) -> list[Path]:
        return [mount.source for mount in self.mounts if not mount.read_only]

    def read_only(self) -> list[Path]:
        return [mount.source for mount in self.mounts if mount.read_only]


class Isolated:
    """Base of sandboxes that confine every command afresh. Subclasses are dataclasses with the
    fields env_file, env, home and read_only, and implement build(); see Docker and Seatbelt.

    HOME is where the conversation's home appears inside; None means at its own path.
    """

    HOME: ClassVar[str | None] = None
    BUILDS_ENV: ClassVar[bool] = True  # the command gets the environment of the sandbox
    env_file: str | Path | None
    env: Mapping[str, str]
    home: str | Path | None
    read_only: Sequence[str | Path]

    async def check(self) -> None:
        for path in self._paths_to_check():
            if path is not None and not Path(path).expanduser().exists():
                raise SandboxError(f"{type(self).__name__}: {path} does not exist")
        await self._check_tool()

    def _paths_to_check(self) -> Sequence[str | Path | None]:
        return (self.env_file, self.home, *self.read_only)

    async def _check_tool(self) -> None:
        """Raise SandboxError if the tool that confines is missing or does not work here."""

    def wrap(self, command, room, *, name, agent, interactive=False, env=None):
        self._prepare_home(room.home)
        return self.build(self.spec(command, room, name=name, agent=agent, interactive=interactive, env=env))

    def build(self, spec: Spec) -> list[str]:
        raise NotImplementedError

    def stop(self, name):
        return None

    async def stop_run(self, run):
        pass

    def spec(
        self,
        command: Sequence[str],
        room: Room,
        *,
        name: str,
        agent: bool,
        interactive: bool,
        env: Mapping[str, str] | None = None,
    ) -> Spec:
        home = Path(self.HOME) if self.HOME else room.home
        mounts = [Mount(room.workspace, room.workspace), Mount(room.home, home)]
        # The host runs git in this directory, so the sandbox must not choose its configuration.
        git = room.workspace / ".git"
        extra = [Path(path).expanduser().resolve() for path in self.read_only]
        for path in ([git] if git.exists() else []) + [*room.read_only, *extra]:
            mounts.append(Mount(path, path, read_only=True))
        environment = {
            **self._environment(home, interactive),
            "GIT_OPTIONAL_LOCKS": "0",
            **self.env,
            **(env or {}),
        }
        credentials = Path(self.env_file).expanduser().resolve() if agent and self.env_file is not None else None
        return Spec(
            tuple(command),
            name,
            room.run,
            room.workspace,
            home,
            tuple(mounts),
            environment,
            credentials,
            agent,
            interactive,
        )

    def _environment(self, home: Path, interactive: bool) -> dict[str, str]:
        return {"HOME": str(home), "TERM": os.environ.get("TERM", "xterm-256color") if interactive else "dumb"}

    def _prepare_home(self, home: Path) -> None:
        if home.exists():
            return
        home.parent.mkdir(parents=True, exist_ok=True)
        if self.home is None:
            home.mkdir()
            return
        # Copy aside and rename, so an interrupted copy is never mistaken for a complete one.
        temporary = home.with_name(f".{home.name}.{uuid4().hex}")
        shutil.copytree(Path(self.home).expanduser(), temporary)
        temporary.rename(home)


# Containers


def _mount(path: Path, *, target: Path | str | None = None, read_only: bool = False) -> str:
    target = target or path
    if "," in f"{path}{target}" or '"' in f"{path}{target}":
        raise SandboxError(f"Containers cannot mount a path containing a comma or quote: {path}")
    return f"--mount=type=bind,src={path},dst={target}" + (",readonly" if read_only else "")


@dataclass(frozen=True)
class _Container(Isolated):
    """One container per turn. It sees the workspace, the run's artifacts and nothing else.

    image           must already exist locally and contain the harness and your project's tools
    env_file        credentials, given to agents but not to checks (docker --env-file format)
    home            directory copied into each new conversation's home, e.g. with .claude/skills
    read_only       extra host paths to expose, such as plugin directories
    network         "bridge", "none", or the name of a network you control
    checks_network  a different network for checks, e.g. "none"; agents need one to reach their API
    """

    image: str
    env_file: str | Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    home: str | Path | None = None
    read_only: Sequence[str | Path] = ()
    network: str = "bridge"
    memory: str | None = "4g"
    cpus: float | None = None
    extra_args: Sequence[str] = ()
    checks_network: str | None = None

    ENGINE: ClassVar[str]
    HOME: ClassVar[str] = "/home/agent"

    async def _check_tool(self) -> None:
        # Start it: `docker image inspect` can miss images that `docker run` finds. 125 means the engine failed.
        result = await self._engine("run", "--rm", "--pull=never", "--network=none", "--entrypoint=true", self.image)
        if result.code == 125:
            raise SandboxError(f"{self._title()}: cannot use image {self.image!r}: {result.stderr.strip()}")

    @classmethod
    def _title(cls) -> str:
        return cls.ENGINE.capitalize()

    async def _engine(self, *args: str) -> Completed:
        try:
            return await run_process([self.ENGINE, *args], cwd="/", timeout=60)
        except FileNotFoundError as exc:
            raise SandboxError(f"{self._title()}: the {self.ENGINE} command is not on PATH") from exc
        except TimeoutError as exc:
            raise SandboxError(f"{self._title()} is not responding") from exc

    def _identity(self) -> list[str]:
        """Options that make files written inside belong to the user outside."""
        return [f"--user={os.getuid()}:{os.getgid()}"]

    def _environment(self, home, interactive):
        return {
            **super()._environment(home, interactive),
            # Bind mounts can appear to belong to another user, which git refuses by default.
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": "*",
        }

    def build(self, spec):
        args = [self.ENGINE, "run", "--rm", "--init", "--pull=never", f"--name={spec.name}"]
        args += ["--interactive", *(["--tty"] if spec.interactive else [f"--label=mickro-factory.run={spec.run}"])]
        args += ["--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=1024"]
        network = self.network if spec.agent or self.checks_network is None else self.checks_network
        args += [f"--network={network}", *self._identity()]
        if self.memory:
            args.append(f"--memory={self.memory}")
        if self.cpus:
            args.append(f"--cpus={self.cpus}")
        args += [_mount(mount.source, target=mount.target, read_only=mount.read_only) for mount in spec.mounts]
        args += [f"--env={key}={value}" for key, value in spec.env.items()]
        if spec.env_file is not None:
            args.append(f"--env-file={spec.env_file}")
        return [*args, f"--workdir={spec.workdir}", *self.extra_args, self.image, *spec.command]

    def stop(self, name):
        return [self.ENGINE, "rm", "--force", name]

    async def stop_run(self, run):
        listed = await self._engine("ps", "--all", "--quiet", f"--filter=label=mickro-factory.run={run}")
        if listed.code:
            raise SandboxError(f"{self._title()}: {listed.stderr.strip()}")
        if ids := listed.stdout.split():
            await self._engine("rm", "--force", *ids)


@dataclass(frozen=True)
class Docker(_Container):
    __doc__ = _Container.__doc__
    ENGINE: ClassVar[str] = "docker"


@dataclass(frozen=True)
class Podman(_Container):
    """Like Docker, with Podman. Rootless Podman maps your user into the container with
    --userns=keep-id, so files the agent writes stay yours. Same options as Docker.
    """

    ENGINE: ClassVar[str] = "podman"

    def _identity(self):
        return ["--userns=keep-id"]


# Local sandboxes: this machine's own programs, with the operating system limiting what they reach


PROXY_PORT = "@PROXY_PORT@"  # replaced by confine.py with the port of its proxy
_CONFINE = Path(__file__).with_name("confine.py")

# Credentials that stay unreadable even inside directories made readable for their programs.
SECRETS = (
    "~/.ssh",
    "~/.aws",
    "~/.azure",
    "~/.gnupg",
    "~/.kube",
    "~/.docker",
    "~/.netrc",
    "~/.npmrc",
    "~/.pypirc",
    "~/.git-credentials",
    "~/.config/gh",
    "~/.config/gcloud",
    "~/.cargo/credentials",
    "~/.cargo/credentials.toml",
    "~/.claude",
    "~/.claude.json",
    "~/Library/Keychains",
)


_LOCAL_OPTIONS = """
    The conversation's home is HOME, so your own login is not visible: give agents a token
    with env_file, as for Docker.

    env_file   credentials, given to agents but not to checks (docker --env-file format)
    env        more environment variables; nothing else is inherited but PATH, locale and user
    home       directory copied into each new conversation's home, e.g. with .claude/skills
    read_only  extra paths to expose read-only, such as plugin directories
    network    True for any host, False for none, or the hosts that HTTPS may reach
    writable   extra paths that may be changed, such as a shared package cache
    readable   extra paths to expose inside hidden directories
    hide       directories that cannot be read, apart from the room and the programs on PATH
"""


@dataclass(frozen=True)
class _Local(Isolated):
    __doc__ = "Runs this machine's own programs, with the operating system limiting what they reach.\n" + _LOCAL_OPTIONS

    env_file: str | Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    home: str | Path | None = None
    read_only: Sequence[str | Path] = ()
    network: bool | Sequence[str] = True
    writable: Sequence[str | Path] = ()
    readable: Sequence[str | Path] = ()
    hide: Sequence[str | Path] = ("~",)

    def __post_init__(self):
        if isinstance(self.network, str):
            raise SandboxError(f"{type(self).__name__}: network is True, False or a list of hosts")

    def _paths_to_check(self):
        return (*super()._paths_to_check(), *self.writable)

    @property
    def _hosts(self) -> list[str] | None:
        return None if isinstance(self.network, bool) else list(self.network)

    def _environment(self, home, interactive):
        keep = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "SHELL")
        return {
            **{name: os.environ[name] for name in keep if name in os.environ},
            **super()._environment(home, interactive),
            "TMPDIR": str(home / "tmp"),
        }

    def _prepare_home(self, home):
        super()._prepare_home(home)
        (home / "tmp").mkdir(exist_ok=True)

    def wrap(self, command, room, *, name, agent, interactive=False, env=None):
        room = Room(
            room.run,
            room.workspace.resolve(),
            room.home.parent.resolve() / room.home.name,
            tuple(path.resolve() for path in room.read_only),
        )
        self._prepare_home(room.home)
        spec = self.spec(command, room, name=name, agent=agent, interactive=interactive, env=env)
        settings = {"env": dict(spec.env), "env_file": str(spec.env_file) if spec.env_file else None}
        settings["allow"] = self._hosts
        return [sys.executable, "-I", "-S", str(_CONFINE), json.dumps(settings), *self.build(spec)]

    def _expand(self, paths: Sequence[str | Path]) -> list[Path]:
        return [Path(path).expanduser().resolve() for path in paths]

    def _room(self, spec: Spec) -> list[Path]:
        """Everything the command may read: what is mounted, and the extra paths."""
        paths = [*spec.writable(), *spec.read_only(), *self._expand(self.writable), *self._expand(self.readable)]
        return list(dict.fromkeys(paths))

    def _hidden(self, spec: Spec) -> tuple[list[Path], list[Path], list[Path]]:
        """Directories to hide; directories of programs on PATH inside them, which stay readable;
        and credentials inside those, which stay hidden."""
        hidden = self._expand(self.hide)
        programs: list[Path] = []
        for entry in spec.env.get("PATH", "").split(os.pathsep):
            if not os.path.isabs(entry):
                continue
            path = Path(entry).resolve()
            if any(path.is_relative_to(directory) for directory in hidden):
                # A bin directory's prefix holds what its programs load, as in ~/.local or ~/.nvm/versions/x.
                programs.append(path.parent if path.name == "bin" else path)
        programs = list(dict.fromkeys(programs))
        secrets = [path for path in self._expand(SECRETS) if any(path.is_relative_to(p) for p in programs)]
        return hidden, programs, secrets


def _quote(path: Path | str) -> str:
    text = str(path)
    if any(character in text for character in '\n\r\x00"\\'):
        raise SandboxError(f"Seatbelt cannot confine a path containing quotes or control characters: {text}")
    return f'"{text}"'


_MACH_SERVICES = (
    "com.apple.audio.systemsoundserver",
    "com.apple.bsd.dirhelper",
    "com.apple.coreservices.launchservicesd",
    "com.apple.distributed_notifications@Uv3",
    "com.apple.FontObjectsServer",
    "com.apple.fonts",
    "com.apple.logd",
    "com.apple.lsd.mapdb",
    "com.apple.PowerManagement.control",
    "com.apple.SecurityServer",
    "com.apple.securityd.xpc",
    "com.apple.system.logger",
    "com.apple.system.notification_center",
    "com.apple.system.opendirectoryd.libinfo",
    "com.apple.system.opendirectoryd.membership",
)


@dataclass(frozen=True)
class Seatbelt(_Local):
    __doc__ = (
        """macOS's own sandbox (sandbox-exec), as Claude Code and Anthropic's sandbox-runtime use it.

    Writes are limited to the workspace and the conversation's home; the repository is read-only.
    Other processes, other apps (Apple Events, `open`) and the Docker socket are out of reach.
    With a list of hosts, HTTPS goes through a proxy that connects only to those.
"""
        + _LOCAL_OPTIONS
    )

    def profile(self, spec: Spec) -> str:
        """The Seatbelt profile for one command. The last rule that matches decides."""

        def rule(action: str, operation: str, paths: Sequence[Path], *, exact: bool = False) -> list[str]:
            kind = "literal" if exact else "subpath"
            return [f"({action} {operation} {' '.join(f'({kind} {_quote(p)})' for p in paths)})"] if paths else []

        rules = [
            "(version 1)",
            "(allow default)",
            # Each of these could reach other programs, or the network, outside the sandbox.
            (
                "(deny appleevent-send file-mount job-creation lsopen mach-lookup mach-priv-task-port"
                " mach-task-name network* process-info-setcontrol signal system-socket)"
            ),
            '(deny file-ioctl (regex #"^/dev/bpf"))',
            '(allow process-exec* (literal "/bin/ps") (with no-sandbox))',
            "(allow process-info* (target same-sandbox))",
            "(allow signal (target same-sandbox))",
            "(allow mach-priv-task-port (target same-sandbox))",
            "(allow mach-lookup " + " ".join(f'(global-name "{name}")' for name in _MACH_SERVICES) + ")",
            "(allow system-socket (require-all (socket-domain AF_SYSTEM) (socket-protocol 2)))",
            "(allow system-socket (socket-domain AF_UNIX))",
        ]
        writable = [*spec.writable(), *self._expand(self.writable)]
        # Sockets only where the command may write: never the Docker socket or another program's.
        rules += [f"(allow network-bind (local unix-socket (subpath {_quote(path)})))" for path in writable] + [
            f"(allow network-outbound (remote unix-socket (subpath {_quote(path)})))" for path in writable
        ]
        if self.network is True:
            rules += [
                "(allow system-socket (socket-domain AF_INET) (socket-domain AF_INET6))",
                '(allow network-bind network-inbound (local ip "*:*"))',
                '(allow network-outbound (remote ip "*:*"))',
                '(allow network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))',
                '(allow mach-lookup (global-name "com.apple.trustd.agent"))',
            ]
        elif self._hosts is not None:
            rules += [
                "(allow system-socket (socket-domain AF_INET) (socket-domain AF_INET6))",
                '(allow network-outbound (remote ip (string-append "localhost:" (param "PROXY_PORT"))))',
            ]
        hidden, programs, secrets = self._hidden(spec)
        rules += rule("deny", "file-read*", hidden)
        rules += rule("allow", "file-read*", programs)
        rules += rule("deny", "file-read*", secrets)
        rules += rule("allow", "file-read*", self._room(spec))
        # Programs look up their own path, which passes through hidden directories.
        rules.append("(allow file-read-metadata (vnode-type DIRECTORY))")
        rules += ["(deny file-write*)", *rule("allow", "file-write*", writable)]
        rules.append(
            '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper")'
            ' (literal "/dev/tty") (regex #"^/dev/ttys[0-9]+$") (regex #"^/dev/fd/"))'
        )
        read_only = spec.read_only()
        rules += rule("deny", "file-write*", read_only) + rule("deny", "file-write*", read_only, exact=True)
        # Typing into the person's terminal would run commands outside once the chat ends.
        rules.append("(if (defined? 'TIOCSTI) (deny file-ioctl (ioctl-command TIOCSTI)))")
        return "\n".join(rules)

    def build(self, spec):
        port = ["-D", f"PROXY_PORT={PROXY_PORT}"] if self._hosts is not None else []
        return ["/usr/bin/sandbox-exec", *port, "-p", self.profile(spec), *spec.command]

    async def _check_tool(self):
        if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists():
            raise SandboxError("Seatbelt: needs macOS and /usr/bin/sandbox-exec")
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch).resolve()
            room = Room("check", work, work / "home")
            command = self.wrap(["/usr/bin/true"], room, name="check", agent=False)
            result = await run_process(command, cwd=work, timeout=30)
        if result.code:
            raise SandboxError(f"Seatbelt: cannot start a sandbox here: {result.stderr.strip()}")


@dataclass(frozen=True)
class Bubblewrap(_Local):
    __doc__ = (
        """Linux namespaces with bubblewrap (bwrap), as Claude Code and Anthropic's sandbox-runtime use it.

    The file system is read-only apart from the workspace and the conversation's home; hidden
    directories are empty; processes, IPC and, without network, the network are private.
    `network` is True or False here: a list of hosts needs Seatbelt.
"""
        + _LOCAL_OPTIONS
    )

    def __post_init__(self):
        super().__post_init__()
        if self._hosts is not None:
            raise SandboxError("Bubblewrap: network must be True or False; a list of hosts needs Seatbelt")

    def build(self, spec):
        args = ["bwrap", "--die-with-parent", "--unshare-all", *(["--share-net"] if self.network else [])]
        if not spec.interactive:
            args.append("--new-session")  # No typing into a terminal; a chat keeps its own.
        args += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
        # Sockets of the user's services (systemd, D-Bus, Docker) could run commands outside.
        if Path(f"/run/user/{os.getuid()}").is_dir():
            args += ["--tmpfs", f"/run/user/{os.getuid()}"]
        for socket in dict.fromkeys(Path(path).resolve() for path in ("/run/docker.sock", "/var/run/docker.sock")):
            if socket.exists():
                args += ["--ro-bind", "/dev/null", str(socket)]
        hidden, programs, secrets = self._hidden(spec)
        for directory in hidden:
            if directory.is_dir():
                args += ["--tmpfs", str(directory)]
        for path in [*programs, *self._expand(self.readable)]:
            if path.exists():
                args += ["--ro-bind", str(path), str(path)]
        for path in secrets:
            if path.is_dir():
                args += ["--tmpfs", str(path)]
            elif path.exists():
                args += ["--ro-bind", "/dev/null", str(path)]
        for path in [*spec.writable(), *self._expand(self.writable)]:
            args += ["--bind", str(path), str(path)]
        for path in spec.read_only():
            args += ["--ro-bind", str(path), str(path)]
        return [*args, "--chdir", str(spec.workdir), "--", *spec.command]

    async def _check_tool(self):
        try:
            result = await run_process(
                ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "true"],
                cwd="/",
                timeout=30,
            )
        except FileNotFoundError as exc:
            raise SandboxError("Bubblewrap: the bwrap command is not on PATH") from exc
        if result.code:
            raise SandboxError(f"Bubblewrap: cannot create a sandbox here: {result.stderr.strip()}")


@dataclass(frozen=True)
class Launcher:
    """Runs commands for one step in its sandbox, and stops them on timeout or cancellation."""

    sandbox: Sandbox
    room: Room
    leash: Leash
    agent: bool = False

    def home(self) -> Path:
        """Where processes in the sandbox find the room's home: Docker mounts it at its own HOME."""
        return Path(getattr(self.sandbox, "HOME", None) or self.room.home)

    async def run(
        self,
        command: Sequence[str],
        *,
        stdin: str = "",
        timeout: float | None = None,
        on_line: OnLine | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Completed:
        name = f"mickro-factory-{uuid4().hex[:12]}"
        # Only when there is one: a sandbox of your own may not know `env`.
        extra = {"env": env} if env else {}
        wrapped = self.sandbox.wrap(command, self.room, name=name, agent=self.agent, **extra)
        # Killing the docker client leaves its container running, hence `stop`.
        return await run_process(
            wrapped,
            cwd=self.room.workspace,
            stdin=stdin,
            timeout=timeout,
            on_line=on_line,
            leash=self.leash,
            stop=self.sandbox.stop(name),
            env=None if getattr(self.sandbox, "BUILDS_ENV", False) else env,  # the sandbox gives the command its own
        )
