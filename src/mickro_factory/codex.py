"""OpenAI's Codex CLI as a harness."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .harness import (
    _KILLED,
    _LIMIT_TEXT,
    _TRANSIENT_TEXT,
    Reply,
    Turn,
    _brief,
    answer_schema,
    forget_conversation,
    parse_answer,
    priced,
    recall_conversation,
    remember_conversation,
)
from .models import FAILED, TransientError, UsageLimitReached

_NAME = "codex"
_CODEX_TRANSIENT = re.compile(r"stream disconnected|rate limit|too many requests|\b429\b", re.IGNORECASE)


def _toml(value: Any) -> str:
    """A value for `codex -c key=value`, which parses it as TOML."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{json.dumps(str(key))} = {_toml(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_toml(item) for item in value) + "]"
    return json.dumps(value)  # strings, numbers and booleans are written the same way in TOML


def _report_item(item: dict, turn: Turn) -> None:
    """Translate one finished item of `codex exec --json`."""
    report = lambda kind, text: turn.report(kind, text.replace(f"{turn.cwd}/", ""))
    kind = item.get("type")
    if kind == "agent_message" and str(item.get("text", "")).strip():
        if parse_answer(item["text"]) is None:
            report("text", item["text"].strip())
    elif kind == "command_execution":
        report("tool", _brief("Bash", {"command": item.get("command")}))
        if str(item.get("aggregated_output") or "").strip():
            report("result", item["aggregated_output"].strip())
    elif kind == "file_change":
        for change in item.get("changes") or []:
            report("tool", f"{str(change.get('kind', 'edit')).capitalize()}  {change.get('path')}")
    elif kind == "mcp_tool_call":
        report("tool", _brief(f"{item.get('server')}:{item.get('tool')}", item.get("arguments")))
    elif kind == "web_search":
        report("tool", _brief("WebSearch", {"query": item.get("query")}))
    elif kind == "error" and item.get("message"):
        report("note", str(item["message"]))


@dataclass(frozen=True)
class Codex:
    """OpenAI Codex CLI, run as `codex exec --json` with the answer constrained by `--output-schema`.

    model         passed as --model
    instructions  added to Codex's own as `developer_instructions`
    sandbox       Codex's sandbox for the commands it runs: read-only, workspace-write or danger-full-access.
                  Unattended turns never ask for approval; a command the sandbox refuses fails.
    config        more `-c key=value` overrides of ~/.codex/config.toml, such as
                  {"sandbox_workspace_write.network_access": True} or {"model_reasoning_effort": "low"}
    extra_args    added to every command, interactive ones included
    price         (input, output) in USD per million tokens, to count turns in dollars; Codex itself
                  reports only tokens. Cached input is counted at the input price.

    Codex chooses its own conversation ids. The factory keeps a map in the room's home, so turns and
    chats in `fac review` continue the right conversation. An interactive step's id is never seen; reopening it
    uses `codex resume --last`, the newest interactive conversation started in the workspace.

    Tokens always count towards a token budget; dollars only with `price`. Files outside the
    workspace are readable in every Codex sandbox mode, so `turn.readable` needs no extra permission.
    """

    model: str | None = None
    instructions: str | None = None
    sandbox: str = "workspace-write"
    config: Mapping[str, Any] = field(default_factory=dict)
    extra_args: Sequence[str] = ()
    executable: str = "codex"
    price: tuple[float, float] | None = None

    def _options(self, turn: Turn, *, unattended: bool) -> list[str]:
        settings: dict[str, Any] = {"sandbox_mode": self.sandbox}
        settings["approval_policy"] = "never" if unattended else "on-request"
        if self.instructions:
            settings["developer_instructions"] = self.instructions
        settings.update(self.config)
        if settings["sandbox_mode"] != "read-only":  # a recipe's read-only agent stays one
            if turn.permissions == "auto":
                settings |= {"approval_policy": "on-request", "approvals_reviewer": "auto_review"}
            elif turn.permissions == "unsafe":
                settings |= {"approval_policy": "never", "sandbox_mode": "danger-full-access"}
        args = [part for key, value in settings.items() for part in ("-c", f"{key}={_toml(value)}")]
        if self.model:
            args += ["--model", self.model]
        return [*args, *self.extra_args]

    def conversation(self, turn: Turn) -> str | None:
        return recall_conversation(turn, _NAME)

    def chat_command(self, turn: Turn) -> list[str]:
        conversation = recall_conversation(turn, _NAME)
        return [self.executable, "resume", *self._options(turn, unattended=False), conversation or "--last"]

    def start_command(self, turn: Turn) -> list[str]:
        conversation = recall_conversation(turn, _NAME) if turn.resume else None
        head = [self.executable, "resume"] if conversation else [self.executable]
        return [*head, *self._options(turn, unattended=False), *([conversation] if conversation else []), turn.prompt]

    async def run(self, turn: Turn) -> Reply:
        conversation = recall_conversation(turn, _NAME) if turn.resume else None
        # --output-schema takes a file, which the sandbox must see too.
        schema = turn.launcher.room.home / ".mickro-factory" / f"codex-schema-{turn.session_id}.json"
        schema.parent.mkdir(parents=True, exist_ok=True)
        schema.write_text(json.dumps(answer_schema(turn)))
        visible = turn.launcher.home() / schema.relative_to(turn.launcher.room.home)
        options = [*self._options(turn, unattended=True), "--json", "--output-schema", str(visible)]
        command = [self.executable, "exec", *(["resume"] if conversation else []), *options]
        command += [conversation, "-"] if conversation else ["-"]  # "-": the prompt comes on stdin
        seen: dict[str, Any] = {"messages": [], "errors": []}

        def on_line(line: str, error: bool) -> None:
            if error or not line.startswith("{"):
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return
            kind = event.get("type")
            if kind == "thread.started" and event.get("thread_id"):
                seen["thread"] = event["thread_id"]
                remember_conversation(turn, _NAME, event["thread_id"])  # now, so that a crash does not lose it
            elif kind == "item.completed" and isinstance(event.get("item"), dict):
                item = event["item"]
                if item.get("type") == "agent_message":
                    seen["messages"].append(str(item.get("text", "")))
                _report_item(item, turn)
            elif kind == "turn.completed":
                seen["usage"] = event.get("usage") or {}
            elif kind == "turn.failed":
                seen["errors"].append(str((event.get("error") or {}).get("message") or "the turn failed"))
            elif kind == "error":
                seen["errors"].append(str(event.get("message") or "error"))

        result = await turn.launcher.run(command, stdin=turn.prompt, timeout=turn.timeout, on_line=on_line)
        finished = "usage" in seen and not result.code  # error events may be retries that worked
        detail = "\n".join(seen["errors"]) or (result.stderr or result.stdout).strip()[-2000:]
        if not finished:
            if _LIMIT_TEXT.search(detail):
                raise UsageLimitReached(f"Codex: {detail}")
            killed = result.code in _KILLED and "usage" not in seen
            if killed or _TRANSIENT_TEXT.search(detail) or _CODEX_TRANSIENT.search(detail):
                raise TransientError(f"codex: {detail or f'exit code {result.code}'}")
            if conversation and "thread" not in seen:
                # The conversation could not be reopened, e.g. its home was removed: start a new one.
                forget_conversation(turn, _NAME)
                return await self.run(replace(turn, resume=False))
            if "thread" not in seen:
                raise RuntimeError(f"codex exited with {result.code}: {detail}")
            return Reply(FAILED, feedback=f"codex: {detail or f'exit code {result.code}'}")
        usage = seen["usage"]
        tokens = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        spent = {"tokens_in": tokens[0], "tokens_out": tokens[1], "cost_usd": priced(self.price, *tokens)}
        answer = parse_answer(seen["messages"][-1], turn.outcomes) if seen["messages"] else None
        if answer is None:
            return Reply(FAILED, feedback="codex: no structured result", **spent)
        return Reply(**answer, **spent)
