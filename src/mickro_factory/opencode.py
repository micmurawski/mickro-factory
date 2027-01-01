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

    The factory's session ids are OpenCode's session ids, with the "ses" it insists on, so later
    rounds, resumed runs and chats continue the same conversation.

    OpenCode has no flag for the final answer, so the harness asks for one JSON object in the prompt
    and reads it out of the agent's last message.

    OpenCode reports what a turn cost, so a dollar budget counts it. A turn it cannot price is
    marked as such, like a turn of a harness without a price.

    A private server is started for every turn, which is what keeps this agent's conversations its
    own. Turn `standalone` off to share OpenCode's background service instead: then its own settings
    are used too, and the configuration below is only part of the picture.

    In `safe` mode the agent may read and edit the workspace, read the directories in `turn.readable`,
    and do what `permissions` allows; the rest is refused, or asked when a person is there.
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

    def _asks(self, turn: Turn) -> bool:
        """Whether an action nobody allowed needs approval. A recipe's read-only agent stays one in every mode."""
        return turn.permissions == "safe" or self.agent == "plan"

    def _rules(self, turn: Turn) -> list[dict]:
        """The permission rules of this turn. The last one that matches wins, so the recipe's come last."""
        recipe = [dict(rule) for rule in self.permissions]
        if not self._asks(turn):
            return recipe  # OpenCode allows the rest by itself
        rule = lambda action, resource, effect: {"action": action, "resource": resource, "effect": effect}
        rules = [
            rule("*", "*", "ask"),  # refused when nobody is there to answer
            # What Claude Code allows without asking: reading the workspace, editing it, and subagents,
            # which these rules bind as well.
            *(rule(action, "*", "allow") for action in ("read", "glob", "grep", "subagent", "question")),
            rule("read", "*.env", "ask"),  # OpenCode's own guard, which the rule above would lift
            rule("read", "*.env.*", "ask"),
            rule("read", "*.env.example", "allow"),
            rule("edit", "*", "deny" if self.agent == "plan" else "allow"),
        ]
        if self.skills:
            rules.append(rule("skill", "*", "allow"))
        # Inputs and skills are outside the workspace: readable, but not to be changed. OpenCode
        # compares real paths, which differ from ours where a directory is a link.
        outside = [
            path for given in (*turn.readable, *self.skills) for path in (Path(given).absolute(), Path(given).resolve())
        ]
        for path in dict.fromkeys(outside):
            rules += [rule("external_directory", f"{path}/*", "allow"), rule("edit", f"{path}/*", "deny")]
        return [*rules, *recipe]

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
        """OpenCode reads its configuration from a file, so the turn's own is pointed at.

        It believes PWD over the directory it is started in, so without it the agent would work where
        `fac` was started, not in its workspace.
        """
        return {"OPENCODE_CONFIG": str(self._config_file(turn)), "PWD": str(turn.cwd)}

    def _prompt(self, turn: Turn, *, unattended: bool) -> str:
        parts = [self.instructions, turn.prompt] if self.instructions else [turn.prompt]
        if unattended:  # with a person, the turn ends when they leave the conversation
            schema = json.dumps(answer_schema(turn), indent=2)
            parts.append(f"When you are done, answer with one JSON object, and nothing else:\n{schema}")
        return "\n\n".join(parts)

    def _options(self, turn: Turn) -> list[str]:
        options = ["--standalone"] if self.standalone else []
        options += ["--session", self._session(turn)]
        if self.model:
            options += ["--model", self.model]
        if self.agent:
            options += ["--agent", self.agent]
        if not self._asks(turn):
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
        prompt = self._prompt(turn, unattended=False)
        return self._shell(turn, [self.executable, *self._options(turn), "--prompt", prompt])

    async def run(self, turn: Turn) -> Reply:
        prompt = self._prompt(turn, unattended=True)
        command = [self.executable, "run", "--format", "json", *self._options(turn), "--", prompt]
        last: dict[str, Any] = {"message": None, "texts": []}  # what the agent's last message says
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
                    if part.get("messageID") != last["message"]:
                        last.update(message=part.get("messageID"), texts=[])
                    last["texts"].append(text)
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
        answer = parse_answer("\n".join(last["texts"]), turn.outcomes)
        if result.code or (errors and answer is None):  # errors before an answer may be retries that worked
            # Never the agent's own words: one that writes about rate limits has not hit one.
            detail = "\n".join(errors) or result.stderr.strip()[-2000:] or f"exit code {result.code}"
            if _LIMIT_TEXT.search(detail):
                raise UsageLimitReached(f"OpenCode: {detail}")
            if result.code in _KILLED or _TRANSIENT_TEXT.search(detail) or _OPENCODE_TRANSIENT.search(detail):
                raise TransientError(f"opencode: {detail}")
            if not last["texts"]:
                raise RuntimeError(f"opencode exited with {result.code}: {detail}")
            answer = {"status": FAILED, "feedback": f"opencode: {detail}"}
        elif answer is None:
            said = "\n".join(last["texts"])[-2000:]
            answer = {"status": FAILED, "feedback": f"opencode: no structured result{': ' + said if said else ''}"}
        read = spent["input"] + spent["read"] + spent["write"]
        written = spent["output"] + spent["reasoning"]
        # No cost for tokens that were used: the price of this turn is unknown.
        cost = spent["cost"] or priced(None, read, written)
        return Reply(**answer, tokens_in=read, tokens_out=written, cost_usd=cost)
