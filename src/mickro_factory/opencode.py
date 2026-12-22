"""OpenCode's CLI as a harness."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from .harness import (
    _KILLED,
    _LIMIT_TEXT,
    _TRANSIENT_TEXT,
    Reply,
    Turn,
    _brief,
    answer_schema,
    parse_answer,
    priced,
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
    price         (input, output) in USD per million tokens, to count turns in dollars your own way

    The factory's session ids are OpenCode's session ids, with the "ses" it insists on, so later
    rounds, resumed runs and chats continue the same conversation.

    OpenCode reports what a turn cost, so a dollar budget counts it. With `price`, its own number
    is not used. Tokens always count towards a token budget.

    A private server is started for every turn, which is what makes this agent's configuration,
    its permissions and its skills its own. Turn `standalone` off to share OpenCode's background
    service instead: then the configuration below is ignored, and the tool's own settings are used.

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
    price: tuple[float, float] | None = None

    reports_dollars: ClassVar[bool] = True  # OpenCode says what a turn cost

    def _session(self, turn: Turn) -> str:
        return f"ses_{turn.session_id}"

    def _permissions(self, turn: Turn) -> list[dict]:
        rules = [dict(rule) for rule in self.permissions]
        if turn.permissions == "safe":
            # A command the recipe does not allow is refused, as it is for the other harnesses.
            rules = [{"action": "shell", "resource": "*", "effect": "ask"}, *rules]
        return rules

    def _config(self, turn: Turn) -> dict:
        config = dict(self.config)
        if self.skills:
            config["skills"] = [*config.get("skills", []), *(str(Path(skill).resolve()) for skill in self.skills)]
        if rules := self._permissions(turn):
            config["permissions"] = [*config.get("permissions", []), *rules]
        return config

    def _prompt(self, turn: Turn) -> str:
        schema = answer_schema(turn)
        answer = "Answer with one JSON object, and nothing else:\n" + json.dumps(schema, indent=2)
        parts = [self.instructions, turn.prompt, answer] if self.instructions else [turn.prompt, answer]
        return "\n\n".join(parts)

    def _common(self, turn: Turn) -> list[str]:
        common = ["--standalone"] if self.standalone else []
        common += ["--session", self._session(turn)]
        if self.model:
            common += ["--model", self.model]
        if self.agent:
            common += ["--agent", self.agent]
        if turn.permissions in ("auto", "unsafe"):
            common.append("--auto")  # everything that is not denied is approved
        return [*common, *self.extra_args]

    def _environment(self, turn: Turn) -> dict[str, str]:
        """OpenCode reads its configuration from the environment, so a turn gets its own."""
        config = self._config(turn)
        return {"OPENCODE_CONFIG_CONTENT": json.dumps(config)} if config else {}

    def conversation(self, turn: Turn) -> str | None:
        return self._session(turn)

    def _shell(self, turn: Turn, command: Sequence[str]) -> list[str]:
        """The command, with the configuration in the environment. A person's terminal runs it."""
        environment = self._environment(turn)
        if not environment:
            return list(command)
        prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in environment.items())
        return ["/bin/sh", "-c", f"{prefix} exec {shlex.join(command)}"]

    def chat_command(self, turn: Turn) -> list[str]:
        return self._shell(turn, [self.executable, *self._common(turn)])

    def start_command(self, turn: Turn) -> list[str]:
        prompt = self._prompt(turn)
        return self._shell(turn, [self.executable, *self._common(turn), "--prompt", prompt])

    async def run(self, turn: Turn) -> Reply:
        command = [self.executable, "run", "--format", "json", *self._common(turn), "--", self._prompt(turn)]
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
                    if parse_answer(text) is None:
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
                errors.append(str((event.get("error") or {}).get("message") or "the turn failed"))

        result = await turn.launcher.run(command, timeout=turn.timeout, on_line=on_line, env=self._environment(turn))
        detail = "\n".join(errors) or (result.stderr or "").strip()[-2000:] or (texts[-1][:2000] if texts else "")
        answer = next((parsed for text in reversed(texts) if (parsed := parse_answer(text))), None)
        if answer is None:
            if _LIMIT_TEXT.search(detail):
                raise UsageLimitReached(f"OpenCode: {detail}")
            if result.code in _KILLED and not texts:
                raise TransientError(f"opencode: {detail or f'exit code {result.code}'}")
            if _TRANSIENT_TEXT.search(detail) or _OPENCODE_TRANSIENT.search(detail):
                raise TransientError(f"opencode: {detail or f'exit code {result.code}'}")
            if not texts:
                raise RuntimeError(f"opencode exited with {result.code}: {detail}")
            return Reply(FAILED, feedback=f"opencode: {detail or 'no structured result'}")
        read = spent["input"] + spent["read"] + spent["write"]
        written = spent["output"] + spent["reasoning"]
        cost = spent["cost"]
        money = {
            "tokens_in": read,
            "tokens_out": written,
            "cost_usd": priced(self.price, read, written) if self.price else (cost or priced(None, read, written)),
        }
        return Reply(**answer, **money)
