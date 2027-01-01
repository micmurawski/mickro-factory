"""Adapters that run one agent turn. A harness owns its own tools and agent loop."""

from __future__ import annotations

import inspect
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from .activity import Kind
from .models import FAILED, Permissions, TransientError, UsageLimitReached
from .process import Completed
from .sandbox import Launcher


@dataclass(frozen=True)
class Turn:
    step: str
    prompt: str
    cwd: Path
    session_id: str
    resume: bool  # session_id already exists
    outcomes: tuple[str, ...]  # statuses the agent may return
    launcher: Launcher  # run processes through this, so they stay in the sandbox
    readable: tuple[Path, ...] = ()  # directories outside cwd that hold inputs
    inputs: dict[str, Any] = field(default_factory=dict)
    feedback: str = ""
    timeout: float | None = None
    report: Callable[[Kind, str], None] = lambda kind, text: None  # shows activity in `fac watch`
    permissions: Permissions = "safe"  # what the agent may do without asking; see models.py


@dataclass(frozen=True)
class Reply:
    status: str
    feedback: str = ""
    summary: str = ""
    cost_usd: float | None = None  # None: the turn used tokens whose price is unknown
    tokens_in: int = 0  # everything the model read, cached or not
    tokens_out: int = 0


def priced(price: tuple[float, float] | None, tokens_in: int, tokens_out: int) -> float | None:
    """Dollars for a turn, from a price in USD per million input and output tokens."""
    if price is None:
        return None if tokens_in or tokens_out else 0.0
    return (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000


class Harness(Protocol):
    async def run(self, turn: Turn) -> Reply:
        """Run one turn. Raise TransientError to have it retried, UsageLimitReached to stop the run until `fac resume`.

        With turn.resume the conversation may still be unknown, if it was stopped very early.
        """
        ...

    def chat_command(self, turn: Turn) -> list[str] | None:
        """Reopen this turn's conversation for a person."""
        ...

    def start_command(self, turn: Turn) -> list[str]:
        """Begin an interactive step for a person."""
        ...

    # Optional, for tools that choose their own ids:
    # def conversation(self, turn: Turn) -> str | None: the tool's id of this conversation, once it is known.


# Claude Code already retries these itself for a while before it gives up.
_TRANSIENT_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
_TRANSIENT_TEXT = re.compile(
    r"overloaded|connection (error|refused|reset)|network|timed out|fetch failed|ECONN|ENOTFOUND|ETIMEDOUT|EAI_AGAIN",
    re.IGNORECASE,
)


# Said by Claude, Codex ("You've hit your usage limit") and Antigravity ("quota reached").
_LIMIT_TEXT = re.compile(r"usage limit|hit your .*limit|quota (reached|exceeded|exhausted)", re.IGNORECASE)
_KILLED = {137, 139, 143}


def answer_schema(turn: Turn) -> dict:
    """The JSON Schema of the final answer that ends a turn."""
    return {
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": list(turn.outcomes)},
            "feedback": {"type": "string"},
            "summary": {"type": "string"},
        },
        "required": ["status", "feedback", "summary"],
        "additionalProperties": False,
    }


def parse_answer(text: str, outcomes: Sequence[str] = ()) -> dict | None:
    """The final answer, if `text` is one: the last JSON object in it, with a status it may return.

    With `outcomes`, an answer with another status is not an answer: the agent may only end a turn
    with one of them.
    """
    objects = list(_objects(text))
    if not objects:
        return None
    try:
        answer = json.loads(objects[-1])
    except json.JSONDecodeError:
        return None
    if not isinstance(answer, dict) or not isinstance(answer.get("status"), str):
        return None
    if outcomes and answer["status"] not in outcomes:
        return None
    return {key: str(answer.get(key) or "") for key in ("status", "feedback", "summary")}


def _objects(text: str) -> Iterator[str]:
    """Every JSON object in the text, in the order they appear."""
    decoder = json.JSONDecoder()
    index = text.find("{")
    while index >= 0:
        try:
            _, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index = text.find("{", index + 1)
            continue
        yield text[index:end]
        index = text.find("{", end)


def _conversation_file(turn: Turn, harness: str) -> Path:
    # The room's home is kept for as long as the conversation can be resumed.
    return turn.launcher.room.home / ".mickro-factory" / f"{harness}-{turn.session_id}"


def remember_conversation(turn: Turn, harness: str, conversation: str) -> None:
    """For tools that choose their own conversation ids: map the factory's session id to theirs."""
    path = _conversation_file(turn, harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(conversation)


def recall_conversation(turn: Turn, harness: str) -> str | None:
    path = _conversation_file(turn, harness)
    return (path.read_text().strip() or None) if path.exists() else None


def forget_conversation(turn: Turn, harness: str) -> None:
    _conversation_file(turn, harness).unlink(missing_ok=True)


def _brief(tool: str, arguments: Any) -> str:
    """A tool call on one line: its most telling argument, or all of them."""
    if isinstance(arguments, dict):
        for key in ("command", "CommandLine", "file_path", "path", "pattern", "url", "query", "skill", "description"):
            if isinstance(arguments.get(key), str):
                return f"{tool}  {arguments[key]}"
    return f"{tool}  {json.dumps(arguments, ensure_ascii=False)}" if arguments else tool


def _report_event(event: dict, report: Callable[[Kind, str], None]) -> None:
    """Translate one line of Claude's event stream."""
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else []:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text" and event["type"] == "assistant" and block["text"].strip():
            report("text", block["text"].strip())
        elif kind == "tool_use" and block["name"] != "StructuredOutput":
            report("tool", _brief(block["name"], block.get("input")))
        elif kind == "tool_result":
            parts = block.get("content") or ""
            if isinstance(parts, list):
                parts = "\n".join(part.get("text", f"[{part.get('type')}]") for part in parts if isinstance(part, dict))
            if parts != "Structured output provided successfully":
                report("result", str(parts).strip())


@dataclass(frozen=True)
class Claude:
    """Claude Code. `skills` are names it can already find; `plugins` are directories to load."""

    model: str | None = None
    system_prompt: str | None = None
    skills: Sequence[str] = ()
    plugins: Sequence[str | Path] = ()
    hooks: dict | None = None
    permission_mode: str = "acceptEdits"
    allowed_tools: Sequence[str] = ()
    disallowed_tools: Sequence[str] = ()
    extra_args: Sequence[str] = ()
    executable: str = "claude"

    def _options(self, turn: Turn) -> list[str]:
        mode = self.permission_mode
        if mode != "plan":  # a recipe's read-only agent stays one
            mode = {"auto": "auto", "unsafe": "bypassPermissions"}.get(turn.permissions, mode)
        args = ["--permission-mode", mode]
        if self.model:
            args += ["--model", self.model]
        system = [self.system_prompt] if self.system_prompt else []
        if self.skills:
            system.append("Use these skills when they apply: " + ", ".join(self.skills))
        if system:
            args += ["--append-system-prompt", "\n\n".join(system)]
        for plugin in self.plugins:
            args += ["--plugin-dir", str(plugin)]
        if self.hooks:
            args += ["--settings", json.dumps({"hooks": self.hooks})]
        # A rule rather than --add-dir, which allows writing and asks a person to trust the directory.
        allowed = [*self.allowed_tools, *(f"Read(/{path}/**)" for path in turn.readable)]
        if allowed:
            args.append("--allowedTools=" + ",".join(allowed))
        if self.disallowed_tools:
            args.append("--disallowedTools=" + ",".join(self.disallowed_tools))
        return [*args, *self.extra_args]

    def _turn_options(self, turn: Turn) -> list[str]:
        return [*self._options(turn), "--resume" if turn.resume else "--session-id", turn.session_id]

    def chat_command(self, turn: Turn) -> list[str]:
        return [self.executable, *self._options(turn), "--resume", turn.session_id]

    def start_command(self, turn: Turn) -> list[str]:
        return [self.executable, *self._turn_options(turn), turn.prompt]

    async def run(self, turn: Turn) -> Reply:
        options = ["--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(answer_schema(turn))]
        data: dict = {}
        limits: dict = {}

        def on_line(line: str, error: bool) -> None:
            if error or not line.startswith("{"):
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return
            if event.get("type") == "result":
                data.update(event)
            elif event.get("type") == "rate_limit_event":
                limits.update(event.get("rate_limit_info") or {})
            elif event.get("type") in {"assistant", "user"}:
                _report_event(event, lambda kind, text: turn.report(kind, text.replace(f"{turn.cwd}/", "")))

        result = await turn.launcher.run(
            [self.executable, "-p", *options, *self._turn_options(turn)],
            stdin=turn.prompt,
            timeout=turn.timeout,
            on_line=on_line,
        )
        if turn.resume and "No conversation found" in result.stdout + result.stderr:
            return await self.run(replace(turn, resume=False))
        self._raise_if_temporary(result, data, limits)
        if not data:
            detail = (result.stderr or result.stdout).strip()[-2000:]
            raise RuntimeError(f"claude exited with {result.code}: {detail}")
        spent = {"cost_usd": data.get("total_cost_usd") or 0.0, **_claude_tokens(data)}
        answer = data.get("structured_output")
        if result.code or data.get("is_error") or not isinstance(answer, dict):
            detail = data.get("result") or data.get("subtype") or "no structured result"
            return Reply(FAILED, feedback=f"claude: {detail}", **spent)
        return Reply(**answer, **spent)

    @staticmethod
    def _raise_if_temporary(result: Completed, data: dict, limits: dict) -> None:
        if not (result.code or data.get("is_error")):
            return
        detail = str(
            data.get("result") or (result.stderr or result.stdout).strip()[-500:] or f"exit code {result.code}"
        )
        if limits.get("status") == "rejected" or _LIMIT_TEXT.search(detail):
            resets = limits.get("resetsAt")
            when = time.strftime(" It resets at %H:%M on %d %b.", time.localtime(resets)) if resets else ""
            raise UsageLimitReached(f"Claude: {detail}{when}")
        killed = result.code in _KILLED and not data
        if killed or data.get("api_error_status") in _TRANSIENT_STATUS or _TRANSIENT_TEXT.search(detail):
            raise TransientError(f"claude: {detail}")


def _claude_tokens(result: dict) -> dict[str, int]:
    """Tokens of every model the turn used (subagents included), or of the main one."""
    models = [usage for usage in (result.get("modelUsage") or {}).values() if isinstance(usage, dict)]
    if models:
        keys = ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
        read = sum(int(usage.get(key) or 0) for usage in models for key in keys)
        return {"tokens_in": read, "tokens_out": sum(int(usage.get("outputTokens") or 0) for usage in models)}
    usage = result.get("usage") or {}
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {
        "tokens_in": sum(int(usage.get(key) or 0) for key in keys),
        "tokens_out": int(usage.get("output_tokens") or 0),
    }


@dataclass(frozen=True)
class Scripted:
    """An offline harness: a function that may write files and returns a Reply. Never sandboxed."""

    function: Callable[[Turn], Reply | Awaitable[Reply]]
    chat: Sequence[str] | None = None

    async def run(self, turn: Turn) -> Reply:
        reply = self.function(turn)
        return await reply if inspect.isawaitable(reply) else reply

    def chat_command(self, turn: Turn) -> list[str] | None:
        return [*self.chat, turn.session_id] if self.chat else None

    def start_command(self, turn: Turn) -> list[str]:
        if not self.chat:
            raise ValueError("An interactive step needs Scripted(chat=[...])")
        return [*self.chat, turn.session_id]
