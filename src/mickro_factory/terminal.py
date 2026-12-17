"""Where windows for people open. Python cannot open one itself, so ask a terminal app.

DefaultTerminal.use(Ghostty())   # or any object with the same open() method
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol


class TerminalError(RuntimeError):
    """The window could not be opened. The review stays pending."""


class Terminal(Protocol):
    def open(self, command: Sequence[str], *, cwd: Path, title: str) -> None:
        """Start command in a new window and return without waiting for it."""
        ...


class Ghostty:
    """Ghostty on macOS, through its AppleScript interface (checked with 1.4.0)."""

    # Values arrive as argv, so paths and titles are never parsed as AppleScript.
    _WINDOW = """
on run argv
    tell application "Ghostty"
        set cfg to new surface configuration
        set command of cfg to item 1 of argv
        set initial working directory of cfg to item 2 of argv
        set win to new window with configuration cfg
        set name override of selected tab of win to item 3 of argv
        activate window win
        return id of win
    end tell
end run
"""

    _TAB = """
on run argv
    tell application "Ghostty"
        set cfg to new surface configuration
        set command of cfg to item 1 of argv
        set initial working directory of cfg to item 2 of argv
        set made to new tab in (first window whose id is (item 4 of argv)) with configuration cfg
        set name override of made to item 3 of argv
    end tell
end run
"""

    # Ghostty keeps a terminal opened with a command until a key is pressed, whatever its
    # settings. So once the command ends, close the terminal from a process that outlives it.
    _THEN_CLOSE = """
"$@"
tell='tell application "Ghostty" to'
export CLOSE="$tell close (first terminal whose id is \\"$(
    osascript -e "$tell get id of (first terminal whose tty is \\"$(tty)\\")")\\")"
nohup /bin/sh -c 'sleep 0.5; osascript -e "$CLOSE"' >/dev/null 2>&1 &
sleep 0.2  # Let nohup take effect before this terminal hangs up.
"""

    def __init__(self) -> None:
        self._window: str | None = None  # where open_tab() puts its tabs

    @staticmethod
    def available() -> bool:
        return sys.platform == "darwin" and any(
            (root / "Ghostty.app").exists() for root in (Path("/Applications"), Path.home() / "Applications")
        )

    def open(self, command: Sequence[str], *, cwd: Path, title: str) -> None:
        self._run(self._WINDOW, self._command(command), str(cwd), title)

    def open_tab(self, command: Sequence[str], *, cwd: Path, title: str) -> None:
        """Like open(), but keep everything opened this way in one window."""
        if self._window is not None:
            try:
                self._run(self._TAB, self._command(command), str(cwd), title, self._window)
                return
            except TerminalError:
                pass  # That window was closed; start another.
        self._window = self._run(self._WINDOW, self._command(command), str(cwd), title)

    @classmethod
    def _command(cls, command: Sequence[str]) -> str:
        return shlex.join(["/bin/sh", "-c", cls._THEN_CLOSE, "sh", *command])

    @staticmethod
    def _run(script: str, *arguments: str) -> str:
        try:
            result = subprocess.run(
                ["osascript", "-", *arguments],
                input=script,
                text=True,
                capture_output=True,
                check=True,
                timeout=30,
            )
            return result.stdout.strip()
        except subprocess.CalledProcessError as exc:
            raise TerminalError(f"Ghostty: {exc.stderr.strip()}") from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TerminalError(f"Ghostty: {exc}") from exc


class NoTerminal:
    """Open nothing. The pending review command is always printed as well."""

    def open(self, command: Sequence[str], *, cwd: Path, title: str) -> None:
        pass


class _DefaultTerminal:
    """The process-wide terminal. Detects one on first use unless use() chose it."""

    def __init__(self) -> None:
        self._backend: Terminal | None = None

    def use(self, terminal: Terminal | None) -> None:
        """Select a backend; None returns to automatic detection."""
        self._backend = terminal

    @property
    def backend(self) -> Terminal:
        if self._backend is None:
            self._backend = Ghostty() if Ghostty.available() else NoTerminal()
        return self._backend

    def open(self, command: Sequence[str], *, cwd: Path, title: str) -> None:
        self.backend.open(command, cwd=cwd, title=title)


DefaultTerminal = _DefaultTerminal()
