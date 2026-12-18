"""Starter recipes that ship with mickro-factory, copied into a project by `fac new`."""

from __future__ import annotations

import shutil
from pathlib import Path

from .dsl import FlowError

STARTERS = Path(__file__).parent / "starters"


def starters() -> list[str]:
    return sorted(path.name for path in STARTERS.iterdir() if (path / "factory.py").is_file())


def copy(name: str, destination: Path) -> Path:
    """Copy starter `name` into `destination`, which must be new or empty. Returns its factory.py."""
    source = STARTERS / name
    if name not in starters():
        raise FlowError(f"No starter named {name!r}. Starters: {', '.join(starters())}")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise FlowError(f"{destination} already exists; choose a new folder")
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    return destination / "factory.py"
