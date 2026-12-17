"""Runs one command, and ends it when the factory is gone, however that happened.

    guard.py LIFELINE LOCK STOP COMMAND...

The factory holds the other end of the LIFELINE pipe. When it exits or crashes the
system closes that end, and the guard kills everything the command started. LOCK is an
open file whose shared lock is held until then, so that a resumed run can wait for it.
STOP is a JSON list: a command that cleans up what killing cannot reach, such as a container.

Executed as a file, with the standard library only, because it starts for every command.
"""

import json
import os
import signal
import subprocess
import sys
import threading

LOOK_EVERY = 2.0  # seconds


class Family:
    """The process groups of a command. Agents run their shell commands in separate groups,
    and those are re-parented when their parent exits, so they are noted while related."""

    def __init__(self, root: int):
        self._root = root
        self._groups = {root}
        self._lock = threading.Lock()

    def look(self) -> None:
        try:
            listing = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid="], capture_output=True, text=True, check=False)
        except OSError:
            return  # Minimal systems have no ps. The command's own group is still killed.
        rows = [tuple(map(int, line.split())) for line in listing.stdout.splitlines()]
        children: dict[int, list[int]] = {}
        group = {}
        for pid, parent, pgid in rows:
            children.setdefault(parent, []).append(pid)
            group[pid] = pgid
        found, queue = set(), [self._root]
        while queue:
            pid = queue.pop()
            if pid in group:
                found.add(group[pid])
            queue += children.get(pid, [])
        with self._lock:
            # Forget groups that ended: their number may be reused by an unrelated program.
            self._groups = ((self._groups & set(group.values())) | found) - {os.getpgrp()}

    def signal(self, number: int) -> None:
        with self._lock:
            for pgid in self._groups:
                try:
                    os.killpg(pgid, number)
                except (ProcessLookupError, PermissionError):
                    pass

    def kill(self) -> None:
        # Stop first, so that nothing new starts between looking and killing.
        self.signal(signal.SIGSTOP)
        self.look()
        self.signal(signal.SIGSTOP)
        self.look()
        self.signal(signal.SIGKILL)


def main() -> int:
    lifeline, _lock, stop, command = int(sys.argv[1]), int(sys.argv[2]), json.loads(sys.argv[3]), sys.argv[4:]
    # The guard must not end before its command. Unlike SIG_IGN, a handler is not inherited.
    for name in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: None)
    try:
        # Neither the pipe nor the lock is inherited, so they mean "this guard is alive".
        child = subprocess.Popen(command, start_new_session=True)
    except OSError as exc:
        print(f"{command[0]}: {exc.strerror}", file=sys.stderr)
        return 127

    family = Family(child.pid)
    cut, ended, killed = threading.Event(), threading.Event(), threading.Event()

    def watch() -> None:
        os.read(lifeline, 1)
        cut.set()
        family.kill()
        killed.set()

    def track() -> None:
        while not ended.wait(LOOK_EVERY):
            family.look()

    for task in (watch, track):
        threading.Thread(target=task, daemon=True).start()
    code = child.wait()
    ended.set()
    if cut.is_set():
        killed.wait(30)
        if stop:
            subprocess.run(stop, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=60)
    else:
        family.signal(signal.SIGKILL)  # Servers and watchers it left running would outlive the step.
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    os._exit(main())
