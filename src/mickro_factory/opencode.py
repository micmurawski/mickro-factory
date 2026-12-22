"""OpenCode's CLI as a harness."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .harness import (
    _KILLED,
    _LIMIT_TEXT,
    _TRANSIENT_TEXT,
    Reply,
    Turn,
    _brief,
    answer_schema,
    parse_answer,
)
from .models import FAILED, TransientError, UsageLimitReached

# OpenCode says "Free usage limit reached" and "quota exceeded", among others.
_OPENCODE_TRANSIENT = re.compile(
    r"rate limit|too many requests|overloaded|stream (disconnected|error)|connection (error|refused|reset)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class OpenCode:
    """OpenCode, run as `opencode run --format json`.

    model         passed as --model, as provider/model
    agent         passed as --agent: build, plan or general
    instructions  put before the prompt
    skills        directories that hold skills; the agent loads the ones that apply
    permissions   rules such as {"action": "shell", "resource": "pytest *", "effect": "allow"}.
                  The last rule that matches wins, so put the general one first.
    config        more of OpenCode's own configuration, merged with the rest
    extra_args    added to every command
    standalone    run a private server, so this agent's configuration is the only one in play
    executable    the program to run

    The factory's session ids are OpenCode's session ids, with the "ses" it insists on, so later
    rounds, resumed runs and chats continue the same conversation.

    OpenCode has no flag for the final answer, so the harness asks for one JSON object in the prompt
    and reads it out of the agent's last message.

    OpenCode reports what a turn cost, so a dollar budget counts it. A turn it cannot price is
    marked as such, like a turn of a harness without a price.

    A private server is started for every turn, which is what keeps this agent's conversations its
    own. Turn `standalone` off to share OpenCode's background service instead: then its own settings
    are used too, and the configuration below is only part of the picture.

    Files outside the workspace are readable in every mode, so `turn.readable` needs no permission.
    """

    model: str | None = None
    agent: str | None = None
    instructions: str | None = None
    skills: Sequence[str | Path] = ()
    permissions: Sequence[Mapping[str, str]] = ()
    config: Mapping[str, Any] = field(default_factory=dict)
    extra_args: Sequence[str] = ()
    standalone: bool = True
    executable: str = "opencode"

    def _session(self, turn: Turn) -> str:
        return f"ses_{turn.session_id}"

    def _rules(self, turn: Turn) -> list[dict]:
        """The permission rules of this turn: what the recipe allows, and what it does not."""
        rules = [dict(rule) for rule in self.permissions]
        if turn.permissions == "safe":
            # What the recipe does not allow is refused, as it is for the other harnesses.
            rules = [{"action": "*", "resource": "*", "effect": "ask"}, *rules]
        rules.append({"action": "edit", "resource": "*", "effect": "allow"})  # as acceptEdits does
        rules.append({"action": "read", "resource": "*.env", "effect": "ask"})  # OpenCode's own guard
        return rules

    def _config(self, turn: Turn) -> dict:
        """The configuration of this turn: the recipe's, on top of OpenCode's own."""
        config = dict(self.config)
        if self.skills:
            config["skills"] = [*config.get("skills", []), *(str(Path(skill).absolute()) for skill in self.skills)]
        if rules := self._rules(turn):
            config["permissions"] = [*config.get("permissions", []), *rules]
        return config

    def _config_file(self, turn: Turn) -> Path:
        """The configuration, written where the agent can read it. Returns its path."""
        path = turn.launcher.room.home / ".mickro-factory" / f"opencode-{turn.session_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self._config(turn)), encoding="utf-8")
        return turn.launcher.home() / path.relative_to(turn.launcher.room.home)

    def _environment(self, turn: Turn) -> dict[str, str]:
        """OpenCode reads its configuration from a file, so the turn's own is pointed at."""
        return {"OPENCODE_CONFIG": str(self._config_file(turn))}

    def _prompt(self, turn: Turn) -> str:
        schema = answer_schema(turn)
        answer = "Answer with one JSON object, and nothing else:\n" + json.dumps(schema, indent=2)
        parts = [self.instructions, turn.prompt, answer] if self.instructions else [turn.prompt, answer]
        return "\n\n".join(parts)

    def _options(self, turn: Turn) -> list[str]:
        options = ["--standalone"] if self.standalone else []
        options += ["--session", self._session(turn)]
        if self.model:
            options += ["--model", self.model]
        if self.agent:
            options += ["--agent", self.agent]
        if turn.permissions in ("auto", "unsafe"):
            options.append("--auto")  # everything that is not denied is approved
        return [*options, *self.extra_args]

    def conversation(self, turn: Turn) -> str | None:
        return self._session(turn)

    def _shell(self, turn: Turn, command: Sequence[str]) -> list[str]:
        """The command, with the configuration in the environment. A person's terminal runs it."""
        prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in self._environment(turn).items())
        return ["/bin/sh", "-c", f"{prefix} exec {shlex.join(command)}"]

    def chat_command(self, turn: Turn) -> list[str]:
        return self._shell(turn, [self.executable, *self._options(turn)])

    def start_command(self, turn: Turn) -> list[str]:
        prompt = self._prompt(turn)
        return self._shell(turn, [self.executable, *self._options(turn), "--prompt", prompt])

    async def run(self, turn: Turn) -> Reply:
        command = [self.executable, "run", "--format", "json", *self._options(turn), "--", self._prompt(turn)]
        texts: list[str] = []
        errors: list[str] = []
        spent = {"input": 0, "output": 0, "reasoning": 0, "read": 0, "write": 0, "cost": 0.0}
        report = lambda kind, text: turn.report(kind, text.replace(f"{turn.cwd}/", ""))

        def on_line(line: str, error: bool) -> None:
            if error or not line.startswith("{"):
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return
            kind, part = event.get("type"), event.get("part") or {}
            if kind == "text":
                text = str(part.get("text") or "").strip()
                if text:
                    texts.append(text)
                    if parse_answer(text, turn.outcomes) is None:
                        report("text", text)
            elif kind == "tool_use":
                state = part.get("state") or {}
                report("tool", _brief(str(part.get("tool") or "tool"), state.get("input")))
                output = str(state.get("output") or "").strip()
                if state.get("status") == "error":
                    report("note", str(state.get("error") or "the tool failed"))
                elif output:
                    report("result", output)
            elif kind == "step_finish":
                tokens = part.get("tokens") or {}
                cache = tokens.get("cache") or {}
                spent["input"] += int(tokens.get("input") or 0)
                spent["output"] += int(tokens.get("output") or 0)
                spent["reasoning"] += int(tokens.get("reasoning") or 0)
                spent["read"] += int(cache.get("read") or 0)
                spent["write"] += int(cache.get("write") or 0)
                spent["cost"] += float(part.get("cost") or 0.0)
            elif kind == "error":
                failure = event.get("error")
                errors.append(
                    str(failure.get("message") if isinstance(failure, dict) else failure or "the turn failed")
                )

        result = await turn.launcher.run(command, timeout=turn.timeout, on_line=on_line, env=self._environment(turn))
        detail = "\n".join(errors) or (result.stderr or "").strip()[-2000:] or (texts[-1][:2000] if texts else "")
        answer = next((parsed for text in reversed(texts) if (parsed := parse_answer(text, turn.outcomes))), None)
        if answer is None:
            if _LIMIT_TEXT.search(detail):
                raise UsageLimitReached(f"OpenCode: {detail}")
            if result.code in _KILLED:
                raise TransientError(f"opencode: {detail or f'exit code {result.code}'}")
            if _TRANSIENT_TEXT.search(detail) or _OPENCODE_TRANSIENT.search(detail):
                raise TransientError(f"opencode: {detail or f'exit code {result.code}'}")
            if not texts:
                raise RuntimeError(f"opencode exited with {result.code}: {detail}")
            return Reply(FAILED, feedback=f"opencode: {detail or 'no structured result'}")
        read = spent["input"] + spent["read"] + spent["write"]
        written = spent["output"] + spent["reasoning"]
        money = {
            "tokens_in": read,
            "tokens_out": written,
            "cost_usd": spent["cost"] or None,  # None: the price of this turn is unknown
        }
        return Reply(**answer, **money)
