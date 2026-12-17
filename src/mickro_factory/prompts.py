"""Reusable prompt text with named placeholders."""

from __future__ import annotations

import re
from dataclasses import dataclass
from textwrap import dedent
from typing import Any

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
