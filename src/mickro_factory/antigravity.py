"""Google Antigravity's CLI, `agy`, as a harness."""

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

_NAME = "agy"
_AGY_TRANSIENT = re.compile(r"rate limit|too many requests|\b429\b", re.IGNORECASE)


@dataclass(frozen=True)
class Antigravity:
    """Antigravity CLI in headless mode: `agy -p ... --output-format stream-json --json-schema ...`.

    model         passed as --model (see `agy models`)
    effort        passed as --effort: low, medium, high, xhigh or max, depending on the model
    instructions  put before the prompt when a conversation starts; agy has no system-prompt flag
    mode          --mode: accept-edits (like Claude's acceptEdits), auto, plan, or "" for your setting
    allow         permission rules such as "command(pytest)" or "read_file(/data)". Headless runs cannot
                  ask, so an action that needs approval is refused and the run goes on.
    settings      more settings.json keys for these sessions only, given with --settings
    extra_args    added to every command, e.g. ["--dangerously-skip-permissions"] inside Docker

    `allow` and the directories in `turn.readable` become `permissions.allow` in --settings, which may
    replace the list in your own settings.json for that session; repeat rules you rely on in `allow`.

    agy chooses its own conversation ids; the factory keeps a map in the room's home. An interactive
    step's id is never seen; reopening it uses `agy --continue`, agy's most recent conversation.
    agy reports tokens, not money: tokens always count towards a token budget; dollars only with `price`,
    (input, output) in USD per million tokens.
    """

    model: str | None = None
    effort: str | None = None
    instructions: str | None = None
    mode: str = "accept-edits"
    allow: Sequence[str] = ()
    settings: Mapping[str, Any] = field(default_factory=dict)
    extra_args: Sequence[str] = ()
    executable: str = "agy"
    price: tuple[float, float] | None = None

    def _options(self, turn: Turn) -> list[str]:
        mode, unsafe = self.mode, False
        if mode != "plan":  # a recipe's read-only agent stays one
            mode = "auto" if turn.permissions == "auto" else mode
            unsafe = turn.permissions == "unsafe" and "--dangerously-skip-permissions" not in self.extra_args
        args = ["--mode", mode] if mode else []
        if unsafe:
            args.append("--dangerously-skip-permissions")
        if self.model:
            args += ["--model", self.model]
        if self.effort:
            args += ["--effort", self.effort]
        settings = dict(self.settings)
        allow = [*self.allow, *(f"read_file({path})" for path in turn.readable)]
        if allow:
            permissions = dict(settings.get("permissions") or {})
            permissions["allow"] = [*permissions.get("allow", []), *allow]
            settings["permissions"] = permissions
        if settings:
            args += ["--settings", json.dumps(settings)]
        return [*args, *self.extra_args]

    def _prompt(self, turn: Turn, conversation: str | None) -> str:
        if self.instructions and not conversation:
            return f"{self.instructions}\n\n{turn.prompt}"
        return turn.prompt

    def conversation(self, turn: Turn) -> str | None:
        return recall_conversation(turn, _NAME)

    def chat_command(self, turn: Turn) -> list[str]:
        conversation = recall_conversation(turn, _NAME)
        return [
            self.executable,
            *self._options(turn),
            *(["--conversation", conversation] if conversation else ["--continue"]),
        ]

    def start_command(self, turn: Turn) -> list[str]:
        conversation = recall_conversation(turn, _NAME) if turn.resume else None
        resume = ["--conversation", conversation] if conversation else []
        return [
            self.executable,
            *self._options(turn),
            *resume,
            "--prompt-interactive",
            self._prompt(turn, conversation),
        ]

    async def run(self, turn: Turn) -> Reply:
        conversation = recall_conversation(turn, _NAME) if turn.resume else None
        command = [self.executable, "--print", self._prompt(turn, conversation)]
        command += ["--output-format", "stream-json", "--json-schema", json.dumps(answer_schema(turn))]
        command += [*self._options(turn), *(["--conversation", conversation] if conversation else [])]
        data: dict = {}
        texts: dict[int, str] = {}
        report = lambda kind, text: turn.report(kind, text.replace(f"{turn.cwd}/", ""))

        def on_line(line: str, error: bool) -> None:
            if error:
                if "permission" in line.lower():  # an action refused for want of approval
                    report("note", line.strip())
                return
            if not line.startswith("{"):
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return
            kind = event.get("event")
            if kind == "init" and event.get("conversation_id"):
                data["conversation"] = event["conversation_id"]
                remember_conversation(turn, _NAME, event["conversation_id"])  # now, so a crash does not lose it
            elif kind == "step_update" and isinstance(event.get("step_update"), dict):
                step = event["step_update"]
                if step.get("step_type") == "agent_response":
                    index = step.get("step_index", -1)
                    texts[index] = texts.get(index, "") + str(step.get("text_delta") or "")
                    text = texts[index].strip()
                    if step.get("state") == "DONE" and text and parse_answer(text) is None:
                        report("text", text)
                elif step.get("step_type") == "tool" and step.get("state") == "DONE":
                    info = step.get("tool_info") or {}
                    report("tool", _brief(str(info.get("name") or step.get("tool_name")), info.get("parameters")))
                    if str(info.get("output") or "").strip():
                        report("result", str(info["output"]).strip())
                    if isinstance(info.get("error"), dict):
                        report("result", str(info["error"].get("message", "")))
            elif kind == "result" and isinstance(event.get("result"), dict):
                data.update(event["result"])

        result = await turn.launcher.run(command, timeout=turn.timeout, on_line=on_line)
        succeeded = data.get("status") == "SUCCESS" and not result.code
        detail = str(data.get("error") or (result.stderr or result.stdout).strip()[-2000:] or f"exit {result.code}")
        if not succeeded:
            if _LIMIT_TEXT.search(detail):
                raise UsageLimitReached(f"Antigravity: {detail}")
            killed = result.code in _KILLED and not data.get("status")
            if killed or _TRANSIENT_TEXT.search(detail) or _AGY_TRANSIENT.search(detail):
                raise TransientError(f"agy: {detail}")
            if conversation and re.search(r"conversation", detail, re.IGNORECASE):
                # The conversation could not be reopened: start a new one.
                forget_conversation(turn, _NAME)
                return await self.run(replace(turn, resume=False))
            if not data:
                raise RuntimeError(f"agy exited with {result.code}: {detail}")
            return Reply(FAILED, feedback=f"agy: {data.get('status')}: {detail}")
        usage = data.get("usage") or {}
        tokens = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        spent = {"tokens_in": tokens[0], "tokens_out": tokens[1], "cost_usd": priced(self.price, *tokens)}
        answer = data.get("structured_output")
        answer = (
            parse_answer(json.dumps(answer), turn.outcomes)
            if isinstance(answer, dict)
            else parse_answer(data.get("response", ""), turn.outcomes)
        )
        if answer is None:
            return Reply(FAILED, feedback="agy: no structured result", **spent)
        return Reply(**answer, **spent)
