"""Run child processes, and make sure that none outlives the factory."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import signal
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path

TAIL = 100_000  # Characters kept of output that is already reported line by line.

OnLine = Callable[[str, bool], None]  # (line, whether it came from stderr)


@dataclass(frozen=True)
class Completed:
    code: int
    stdout: str
    stderr: str


class Leash:
    """Ties a run's processes to this one, through guard.py and a lock file."""

    def __init__(self, lock: Path):
        self._lock = lock

    @contextmanager
    def command(
        self, command: Sequence[str], stop: Sequence[str] | None
    ) -> Iterator[tuple[list[str], tuple[int, int]]]:
        """The guarded command and the descriptors to pass on. Leaving the block cuts the lifeline."""
        lock = os.open(self._lock, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_SH)
        read, write = os.pipe()
        guard = [sys.executable, "-I", "-S", str(Path(__file__).with_name("guard.py"))]
        try:
            yield [*guard, str(read), str(lock), json.dumps(list(stop or [])), *command], (read, lock)
        finally:
            for descriptor in (write, read, lock):
                os.close(descriptor)

    async def wait_for_others(self, timeout: float = 30) -> None:
        """Wait until every process of an earlier attempt has ended."""
        with self._lock.open("a") as file:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise RuntimeError(
                            "Agents of an earlier attempt are still stopping; try again shortly"
                        ) from None
                    await asyncio.sleep(0.1)


async def _read(stream: asyncio.StreamReader, on_line: Callable[[str], None] | None) -> str:
    """Collect a stream. Lines may be of any length, which readline() would refuse."""
    if on_line is None:
        return (await stream.read()).decode(errors="replace")
    tail, rest = "", b""
    while chunk := await stream.read(65536):
        *lines, rest = (rest + chunk).split(b"\n")
        for line in lines:
            text = line.decode(errors="replace")
            tail = (tail + text + "\n")[-TAIL:]
            on_line(text)
    if rest:
        text = rest.decode(errors="replace")
        tail = (tail + text)[-TAIL:]
        on_line(text)
    return tail


async def run_process(
    command: Sequence[str],
    *,
    cwd: Path | str,
    stdin: str = "",
    timeout: float | None = None,
    on_line: OnLine | None = None,
    leash: Leash | None = None,
    stop: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> Completed:
    """Wait for a command. With on_line, output is reported live and only its end is returned.

    With a leash the command also ends if this process dies; `stop` then cleans up after it.
    `env` adds variables to the command's environment.
    """
    with leash.command(command, stop) if leash else nullcontext((command, ())) as (full, descriptors):
        process = await _start(full, cwd, descriptors, env)
        try:
            async with asyncio.timeout(timeout):
                return await _communicate(process, stdin, on_line)
        except BaseException as exc:  # noqa: BLE001 - Raised again below, once the command has ended.
            if not leash:
                _kill(process)
            failure = exc
    # The lifeline is cut now. Give the guard time to stop the command and its container.
    try:
        async with asyncio.timeout(70 if leash else None):
            await process.wait()
    except TimeoutError:
        _kill(process)
    raise failure


async def run_to_end(command: Sequence[str], *, cwd: Path | str, lock: Path | None = None) -> Completed:
    """Run a short command that must not be cut off, such as git.

    It completes even when the caller is cancelled. It holds the run's lock itself, so that
    a resumed run also waits for it if this process dies.
    """
    descriptors = ()
    if lock is not None:
        descriptor = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        descriptors = (descriptor,)

    async def work() -> Completed:
        try:
            process = await _start(command, cwd, descriptors)
        finally:
            for descriptor in descriptors:
                os.close(descriptor)
        return await _communicate(process, "", None)

    task = asyncio.create_task(work())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait([task])
        raise


def _kill(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


async def _start(
    command: Sequence[str], cwd: Path | str, descriptors: Sequence[int], env: Mapping[str, str] | None = None
) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        pass_fds=descriptors,
        env={**os.environ, **env} if env else None,
    )


async def _communicate(process: asyncio.subprocess.Process, stdin: str, on_line: OnLine | None) -> Completed:
    async def feed() -> None:
        with suppress(BrokenPipeError, ConnectionResetError):  # It may exit without reading.
            process.stdin.write(stdin.encode())
            await process.stdin.drain()
        process.stdin.close()

    def reporter(error: bool) -> Callable[[str], None] | None:
        return (lambda line: on_line(line, error)) if on_line else None

    _, out, err = await asyncio.gather(
        feed(), _read(process.stdout, reporter(False)), _read(process.stderr, reporter(True))
    )
    await process.wait()
    return Completed(process.returncode, out, err)
