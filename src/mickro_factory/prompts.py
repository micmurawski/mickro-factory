"""Reusable prompt text with named placeholders."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Any

from .dsl import FlowError

_PLACEHOLDER = re.compile(r"\{\{([A-Za-z_]\w*)\}\}|\{([A-Za-z_]\w*)\}")


@dataclass(frozen=True)
class PromptTemplate:
    """Text with {name} placeholders.

    Only {name} is special, so JSON and code can be pasted unchanged. Write {{name}}
    for a literal {name}. Common indentation and surrounding blank lines are removed.
    """

    text: str

    @property
    def names(self) -> frozenset[str]:
        return frozenset(match[2] for match in _PLACEHOLDER.finditer(self.text) if match[2])

    def fill(self, /, **values: Any) -> str:
        """Replace every placeholder; a missing or unknown name is an error."""
        problems = [
            f"{label}: {', '.join(sorted(names))}"
            for label, names in (("missing", self.names - values.keys()), ("unknown", values.keys() - self.names))
            if names
        ]
        if problems:
            raise ValueError(f"Cannot fill prompt ({'; '.join(problems)})")
        # One pass, so braces inside a value are never treated as placeholders.
        return _PLACEHOLDER.sub(
            lambda match: f"{{{match[1]}}}" if match[1] else str(values[match[2]]), dedent(self.text).strip()
        )


class Prompts:
    """A folder of Markdown prompts, one per file: `prompts.spec` is spec.md, `prompts.spec_review` spec-review.md.

    A relative folder is found beside the file that creates it, so a recipe and its prompts move together.
    The files are read once, when the recipe loads; a missing prompt is an error then, not mid-run.
    """

    def __init__(self, folder: str | Path = "prompts"):
        path = Path(folder).expanduser()
        if not path.is_absolute():
            caller = sys._getframe(1).f_globals.get("__file__")
            path = (Path(caller).resolve().parent if caller else Path.cwd()) / path
        if not path.is_dir():
            raise FlowError(f"No prompts folder at {path}")
        self.folder = path
        self._texts = {file.stem: file.read_text(encoding="utf-8").strip() for file in sorted(path.glob("*.md"))}

    def __getitem__(self, name: str) -> str:
        if name in self._texts:
            return self._texts[name]
        raise FlowError(f"No prompt {name}.md in {self.folder}. Found: {', '.join(self._texts) or 'none'}")

    def __getattr__(self, name: str) -> str:
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name] if name in self._texts else self[name.replace("_", "-")]

    def __iter__(self) -> Iterator[str]:
        return iter(self._texts)
