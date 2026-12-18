"""The Claude Code skill that ships with mickro-factory, versioned with it."""

from __future__ import annotations

import re
import shutil
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version
from pathlib import Path

NAME = "mickro-factory"
SOURCE = Path(__file__).parent / "skill"


def library_version() -> str:
    try:
        return _version(NAME)
    except PackageNotFoundError:  # running from a checkout that is not installed
        return "unknown"


def skill_version(directory: Path) -> str | None:
    """The version in a skill's SKILL.md, or None when it is missing or has none."""
    try:
        text = (directory / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return None
    front = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    found = front and re.search(r"^\s+version:\s*(\S+)\s*$", front.group(1), re.MULTILINE)
    return found.group(1) if found else None


def target(project: bool) -> Path:
    """Where Claude Code finds personal skills, or this project's skills."""
    base = Path.cwd() / ".claude" if project else Path.home() / ".claude"
    return base / "skills" / NAME


def install(destination: Path) -> tuple[str | None, str | None]:
    """Replace the installed skill with this version's. Returns (before, after)."""
    before = skill_version(destination)
    if destination.exists() and not _ours(destination):
        raise ValueError(f"{destination} holds something else; move it away to install the skill there")
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE, destination, ignore=shutil.ignore_patterns("__pycache__"))
    return before, skill_version(destination)


def _ours(directory: Path) -> bool:
    try:
        text = (directory / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(rf"^name:\s*{NAME}\s*$", text, re.MULTILINE) is not None
