"""Where a step's processes run: directly on this machine, or in a throwaway container."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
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
        self, command: Sequence[str], room: Room, *, name: str, agent: bool, interactive: bool = False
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

    async def check(self) -> None:
        pass

    def wrap(self, command, room, *, name, agent, interactive=False):
        return list(command)

    def stop(self, name):
        return None

    async def stop_run(self, run):
        pass


def _mount(path: Path, *, target: Path | str | None = None, read_only: bool = False) -> str:
    target = target or path
    if "," in f"{path}{target}" or '"' in f"{path}{target}":
        raise SandboxError(f"Docker cannot mount a path containing a comma or quote: {path}")
    return f"--mount=type=bind,src={path},dst={target}" + (",readonly" if read_only else "")


@dataclass(frozen=True)
class Docker:
    """One container per turn. It sees the workspace, the run's artifacts and nothing else.

    image      must already exist locally and contain the harness and your project's tools
    env_file   credentials, given to agents but not to checks (docker --env-file format)
    home       directory copied into each new conversation's home, e.g. with .claude/skills
    read_only  extra host paths to expose, such as plugin directories
    network    "bridge", "none", or the name of a network you control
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

    HOME = "/home/agent"

    async def check(self) -> None:
        for path in (self.env_file, self.home, *self.read_only):
            if path is not None and not Path(path).expanduser().exists():
                raise SandboxError(f"Docker: {path} does not exist")
        # Start it: `docker image inspect` can miss images that `docker run` finds. 125 means Docker itself failed.
        result = await self._docker("run", "--rm", "--pull=never", "--network=none", "--entrypoint=true", self.image)
        if result.code == 125:
            raise SandboxError(f"Docker: cannot use image {self.image!r}: {result.stderr.strip()}")

    @staticmethod
    async def _docker(*args: str) -> Completed:
        try:
            return await run_process(["docker", *args], cwd="/", timeout=60)
        except FileNotFoundError as exc:
            raise SandboxError("Docker: the docker command is not on PATH") from exc
        except TimeoutError as exc:
            raise SandboxError("Docker is not responding") from exc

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

    def wrap(self, command, room, *, name, agent, interactive=False):
        self._prepare_home(room.home)
        args = ["docker", "run", "--rm", "--init", "--pull=never", f"--name={name}"]
        args += ["--interactive", *(["--tty"] if interactive else [f"--label=mickro-factory.run={room.run}"])]
        args += ["--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=1024"]
        args += [f"--network={self.network}", f"--user={os.getuid()}:{os.getgid()}"]
        if self.memory:
            args.append(f"--memory={self.memory}")
        if self.cpus:
            args.append(f"--cpus={self.cpus}")
        args += [_mount(room.workspace), _mount(room.home, target=self.HOME)]
        # The host runs git in this directory, so the sandbox must not choose its configuration.
        git = room.workspace / ".git"
        hidden = [git] if git.exists() else []
        extra = [Path(path).expanduser().resolve() for path in self.read_only]
        args += [_mount(path, read_only=True) for path in (*hidden, *room.read_only, *extra)]
        environment = {
            "HOME": self.HOME,
            "TERM": os.environ.get("TERM", "xterm-256color") if interactive else "dumb",
            # Bind mounts can appear to belong to another user, which git refuses by default.
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": "*",
            "GIT_OPTIONAL_LOCKS": "0",
            **self.env,
        }
        args += [f"--env={key}={value}" for key, value in environment.items()]
        if agent and self.env_file is not None:
            args.append(f"--env-file={Path(self.env_file).expanduser().resolve()}")
        return [*args, f"--workdir={room.workspace}", *self.extra_args, self.image, *command]

    def stop(self, name):
        return ["docker", "rm", "--force", name]

    async def stop_run(self, run):
        listed = await self._docker("ps", "--all", "--quiet", f"--filter=label=mickro-factory.run={run}")
        if listed.code:
            raise SandboxError(f"Docker: {listed.stderr.strip()}")
        if ids := listed.stdout.split():
            await self._docker("rm", "--force", *ids)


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
        self, command: Sequence[str], *, stdin: str = "", timeout: float | None = None, on_line: OnLine | None = None
    ) -> Completed:
        name = f"mickro-factory-{uuid4().hex[:12]}"
        wrapped = self.sandbox.wrap(command, self.room, name=name, agent=self.agent)
        # Killing the docker client leaves its container running, hence `stop`.
        return await run_process(
            wrapped,
            cwd=self.room.workspace,
            stdin=stdin,
            timeout=timeout,
            on_line=on_line,
            leash=self.leash,
            stop=self.sandbox.stop(name),
        )
