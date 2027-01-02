"""The `fac` command."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from rich.console import Console

from . import git
from .dsl import FlowError, check_name
from .journal import Journal, RunActive, active
from .models import BLOCKED, DONE, PERMISSIONS, REVISE
from .progress import RUNNING
from .recipe import load_flow
from .review import Ticket, pending
from .sandbox import SandboxError
from .scaffold import copy, starters
from .skill import FOLDERS, SOURCE, install, library_version, skill_version, targets
from .status import LAUNCH, Chat, default_home, load, load_all
from .watch import choose, find, follow, follow_all, show_agents, show_runs


def _plain(text: str) -> str:
    """Agent text must not control the reviewer's terminal."""
    return re.sub(r"[^\S\n\t ]|[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _feedback() -> str:
    print("What should change? Finish with an empty line.")
    lines = []
    while line := input("> ").strip():
        lines.append(line)
    return "\n".join(lines)


def _git(ticket: Ticket, *args: str) -> None:
    # Inspecting a nested repository would run programs named in its config.
    safe = ["-c", "core.fsmonitor=false", "-c", "diff.ignoreSubmodules=all"]
    subprocess.run(["git", *safe, "-C", ticket.request.workspace, *args], check=False)


def _stop(ticket: Ticket) -> None:
    if ticket.request.stop:
        subprocess.run(ticket.request.stop, check=False, capture_output=True)


def _chat(ticket: Ticket) -> bool:
    """Run the conversation; whether it ended normally."""
    request = ticket.request
    command = request.chat if ticket.started or not request.start else request.start
    if command is None:
        print("This step has no conversation to resume.")
        return False
    ticket.mark_started()
    _stop(ticket)  # A chat abandoned in a closed window may still be running.
    try:
        return subprocess.run(command, cwd=request.chat_cwd or request.workspace, check=False).returncode == 0
    except OSError as exc:
        print(f"Could not start the conversation: {exc}")
        return False
    finally:
        _stop(ticket)


def _finished(ticket: Ticket) -> bool:
    """Whether an interactive step wrote its outputs, at least one of them since it was requested."""
    if any(Path(file).is_dir() and not any(Path(file).glob("task-*.md")) for file in ticket.request.files.values()):
        return False
    files = [Path(file) for file in _review_files(ticket.request.files)]
    since = ticket.file.stat().st_mtime
    return bool(files) and all(f.is_file() for f in files) and any(f.stat().st_mtime >= since for f in files)


def _accept(ticket: Ticket) -> int:
    print("Result written, continuing.")
    try:
        ticket.decide(DONE)
    except FileExistsError:
        print("Already answered elsewhere.")
    return 0


def _review_files(files: dict[str, str]) -> list[str]:
    """Expand any directory artifact into its index and task files for viewing."""
    paths: list[str] = []
    for file in files.values():
        path = Path(file)
        if path.is_dir():
            index = path / "tasks.md"
            if index.is_file():
                paths.append(str(index))
            paths.extend(str(item) for item in sorted(path.glob("task-*.md")))
        else:
            paths.append(file)
    return paths


def review(ticket: Ticket) -> int:
    request = ticket.request
    ticket.mark_open()
    interactive = request.kind == "interactive"
    # Leaving the conversation is enough when it produced something; closing the window is not.
    if interactive and not ticket.started and _chat(ticket) and _finished(ticket):
        return _accept(ticket)
    options = {"a": "accept result" if interactive else "approve", "b": "block"}
    if not interactive:
        options["r"] = "request changes"
    if request.chat:
        options["c"] = "chat"
    if request.files:
        options["v"] = "view files"
    if request.base:
        options["d"] = "diff"
    options["q"] = "quit, decide later"
    while True:
        print(f"\n=== {request.path}  (run {request.run_id}) ===")
        for text in (request.instructions, request.context):
            if text:
                print(_plain(text) + "\n")
        for name, file in request.files.items():
            print(f"  {name}: {file}")
        if request.base:
            _git(ticket, "--no-pager", "status", "--short")
            _git(ticket, "--no-pager", "diff", "--stat", request.base)
        print("\n" + "  ".join(f"[{key}] {label}" for key, label in options.items()))
        choice = input("> ").strip().lower()[:1]
        if choice not in options:
            continue
        if choice == "q":
            print("Still pending.")
            return 1
        if choice == "c":
            if _chat(ticket) and interactive and _finished(ticket):
                return _accept(ticket)
        elif choice == "v":
            pager = shlex.split(os.environ.get("PAGER", "less"))
            subprocess.run([*pager, *_review_files(request.files)], check=False)
        elif choice == "d":
            _git(ticket, "diff", request.base)
        else:
            feedback = "" if choice == "a" else _feedback()
            if choice == "r" and not feedback:
                print("Changes need a description.")
                continue
            try:
                ticket.decide({"a": DONE, "r": REVISE, "b": BLOCKED}[choice], feedback)
            except FileExistsError:
                print("Already answered elsewhere.")
            return 0


def _run_directory(home: Path, run_id: str | None) -> Path:
    """The named run, or the one most recently active."""
    if run_id is None:
        runs = load_all(home)
        if not runs:
            raise FlowError("No runs yet. Start one with: fac run recipe.py")
        run_id = runs[0].run_id
    check_name(run_id)
    directory = home / "runs" / run_id
    if load(directory) is None:
        raise FlowError(f"No run with id {run_id!r}. See: fac list runs")
    return directory


def _inputs(pairs: list[str]) -> dict[str, str] | None:
    if bad := [pair for pair in pairs if "=" not in pair]:
        raise FlowError(f"Inputs look like NAME=VALUE, not {bad[0]!r}")
    return dict(pair.split("=", 1) for pair in pairs) or None


def _resume(args: argparse.Namespace) -> int:
    """Continue a run with the options it was started with."""
    if args.id is None:
        unfinished = [run for run in load_all(args.home) if run.result != DONE and not run.running]
        if not unfinished:
            raise FlowError("No unfinished runs. See: fac list runs")
        args.id = unfinished[0].run_id
    directory = _run_directory(args.home, args.id)
    if not (directory / LAUNCH).exists():
        raise FlowError(f"{args.id!r} was started from Python: run that script again with run_id={args.id!r}")
    launch = json.loads((directory / LAUNCH).read_text(encoding="utf-8"))
    args.recipe, args.workspace, args.input, args.in_place = launch["recipe"], None, [], False
    args.budget = args.budget if args.budget is not None else launch["budget"]
    if args.budget_tokens is None:
        args.budget_tokens = launch.get("budget_tokens")
    args.permissions = args.permissions or launch.get("permissions")
    os.chdir(launch["cwd"])  # Recipes may contain relative paths.
    print(f"Continuing {args.id}", file=sys.stderr)
    return _run(args)


def _stop_run(args: argparse.Namespace) -> int:
    """Stop a running run as Ctrl-C in its window would: agents are stopped, and the run can be resumed."""
    if args.id is None:
        running = [run.run_id for run in load_all(args.home) if run.running]
        if len(running) != 1:
            raise FlowError(
                f"Runs running: {', '.join(running)}. Name one with --id" if running else "No run is running"
            )
        args.id = running[0]
    directory = _run_directory(args.home, args.id)
    status = load(directory)
    # The lock, not the pid alone: a pid of a run that crashed may belong to another process by now.
    if status is None or not status.running or not active(directory):
        raise FlowError(f"Run {args.id!r} is not running")
    os.kill(status.pid, signal.SIGTERM)
    deadline = time.monotonic() + args.wait
    while active(directory):
        if time.monotonic() > deadline:
            print(f"Asked {args.id} to stop; it is still stopping its agents", file=sys.stderr)
            return 1
        time.sleep(0.2)
    print(f"Stopped {args.id}. Continue with: fac resume --id {args.id}", file=sys.stderr)
    return 0


def _retry(args: argparse.Namespace) -> int:
    """Forget how steps ended, so that resuming runs them again."""
    directory = _run_directory(args.home, args.id)
    if (run := load(directory)) is not None and run.result == DONE:
        raise FlowError(f"Run {directory.name!r} has already finished. Use another --id to run it again.")
    journal = Journal(directory)
    try:
        if not args.steps:
            steps = journal.moved_on()
            print("\n".join(steps) if steps else "No step to retry: fac resume runs failed steps again by itself.")
            print("A task of an each, finished or not: fac retry 'tasks[ID]'", file=sys.stderr)
            return 0
        for path in args.steps:
            journal.retry(path)
    finally:
        journal.close()
    print(
        f"Run again on resume: {', '.join(args.steps)}. Continue with: fac resume --id {directory.name}",
        file=sys.stderr,
    )
    return 0


def _run(args: argparse.Namespace) -> int:
    flow = load_flow(args.recipe)
    args.id = args.id or uuid4().hex[:8]
    workspace, isolate = args.workspace, not args.in_place
    check_name(args.id)
    directory = args.home / "runs" / args.id
    if earlier := load(directory):
        if earlier.result == DONE:
            raise FlowError(f"Run {args.id!r} has already finished. Use another --id to run it again.")
        with (directory / "journal.jsonl").open(encoding="utf-8") as journal:
            start = json.loads(journal.readline())
        workspace, isolate = workspace or start["source"], isolate and start["isolate"]
    run = flow.run(
        _inputs(args.input),
        workspace=workspace or ".",
        run_id=args.id,
        isolate=isolate,
        budget_usd=args.budget,
        budget_tokens=args.budget_tokens,
        home=args.home,
        progress=not args.quiet,
        permissions=args.permissions or "safe",
    )
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    file, _, name = args.recipe.rpartition(":") if not Path(args.recipe).exists() else (args.recipe, "", "")
    recipe = f"{Path(file).expanduser().resolve()}{f':{name}' if name else ''}"
    launch = {
        "recipe": recipe,
        "budget": args.budget,
        "budget_tokens": args.budget_tokens,
        "permissions": args.permissions or "safe",
        "cwd": str(Path.cwd()),
    }
    (directory / LAUNCH).write_text(json.dumps(launch), encoding="utf-8")
    for name in (signal.SIGTERM, signal.SIGHUP):  # Stop as cleanly as with Ctrl-C.
        signal.signal(name, lambda *_: signal.raise_signal(signal.SIGINT))
    result = asyncio.run(run)
    print(f"{result.status}  {result.branch or result.workspace}")
    return 0 if result.status == DONE else 1


def _watch(args: argparse.Namespace) -> int:
    directory, console = _run_directory(args.home, args.id), Console(highlight=False)
    if args.all:

        def command(agent: str) -> list[str]:
            base = [sys.executable, "-m", "mickro_factory", "--home", str(args.home), "watch"]
            return [*base, "--id", directory.name, "--linger", "5", agent]

        return follow_all(directory, command, console)
    status = load(directory)
    agent = args.agent or choose(status, console)
    if agent is None:
        return 1
    if find(status, agent) is None:
        names = ", ".join(row.name for _, row in status.walk())
        raise FlowError(f"No agent named {agent!r} in {directory.name}. Agents: {names}")
    return follow(directory, agent, console, linger=args.linger)


def _open_chat(args: argparse.Namespace) -> int:
    """Open an agent's conversation, to look into it or continue it by hand."""
    directory = _run_directory(args.home, args.id)
    status = load(directory)
    name, _, stage = args.agent.partition("/")
    if (agent := find(status, name)) is None:
        raise FlowError(f"No agent named {name!r} in {directory.name}. See: fac list agents")
    stages = [conversation.stage for conversation in agent.sessions if conversation.open]
    if not stages or (stage and stage not in stages):
        known = f"It has: {', '.join(stages)}" if stages else "It has none"
        raise FlowError(f"{args.agent!r} has no conversation to open. {known}")
    if status.running and agent.state == RUNNING:
        how = "Answer it with: fac review" if agent.asking else "Follow it with: fac watch"
        raise FlowError(f"{name!r} is still working, and two at once would garble its conversation. {how}")
    if (chat := Chat.load(directory, name, stage or stages[-1])) is None:
        raise FlowError(f"How to open {args.agent!r} was not recorded")
    if not Path(chat.cwd).is_dir():
        raise FlowError(f"The directory of this conversation is gone: {chat.cwd}")

    def closed(*_):
        raise EOFError  # Closing the window must still end a sandboxed chat.

    signal.signal(signal.SIGHUP, closed)
    try:
        return subprocess.run(chat.command, cwd=chat.cwd, check=False).returncode
    except OSError as exc:
        raise FlowError(f"Could not start the conversation: {exc}") from exc
    except EOFError:
        return 1
    finally:
        if chat.stop:
            subprocess.run(chat.stop, check=False, capture_output=True)


def _top(args: argparse.Namespace) -> int:
    directory = _run_directory(args.home, args.id)
    try:
        from .top import Top
    except ImportError as exc:
        if not (exc.name or "").startswith(("textual", "rich")):
            raise
        print("fac top needs Textual. Install it with: pip install 'mickro-factory[tui]'", file=sys.stderr)
        return 1
    Top(directory, args.home).run()
    return 0


def _check(args: argparse.Namespace) -> int:
    """Validate a recipe without running anything."""
    flow = load_flow(args.recipe)
    flow.validate(_inputs(args.input) or ())
    print(flow.to_mermaid())
    print(f"{flow.name}: ok", file=sys.stderr)
    return 0


def _new(args: argparse.Namespace) -> int:
    """Copy a starter recipe into a new folder."""
    recipe = copy(args.starter, args.directory)
    shown = args.directory.as_posix().rstrip("/")
    print(f"Created {shown}/ from the {args.starter} starter. Next:")
    settings = next(folder for folder in (args.directory / "sdlc", args.directory) if folder.is_dir()).as_posix()
    print(f"  1. Read {shown}/README.md, then set your commands at the top of {settings}/factory.py.")
    prompts = f"; each step's prompt is a file in {settings}/prompts/" if Path(settings, "prompts").is_dir() else ""
    print(f"  2. Keep, change or remove stages{prompts}.")
    print("  3. To run the agents with another tool, set HARNESS at the top of that file.")
    print(f"  4. fac check {recipe.as_posix()}")
    budget = re.search(r"--budget \d+", recipe.read_text(encoding="utf-8"))  # the one its docstring suggests
    print(f"  5. fac run {recipe.as_posix()} {budget[0] if budget else '--budget 30'}")
    return 0


def _skill(args: argparse.Namespace) -> int:
    packaged = skill_version(SOURCE)
    places = targets(args.project, args.harness or FOLDERS)
    if args.do == "install":
        if not args.harness:  # update every copy there is; the first one is Claude Code's
            places = {path: who for path, who in places.items() if skill_version(path)} or targets(
                args.project, ["claude"]
            )
        for path, who in places.items():
            before, after = install(path)
            change = f"{before} -> {after}" if before and before != after else after
            print(f"Installed the mickro-factory skill {change} for {' and '.join(who)} in {path}")
        return 0
    print(f"mickro-factory {library_version()}, skill {packaged}")
    for path, who in places.items():
        installed, names = skill_version(path), " and ".join(who)
        command = f"fac skill install --harness {who[0]}{' --project' * args.project}"
        if installed is None:
            print(f"{names}: Not installed in {path}. Install it with: {command}")
        elif installed != packaged:
            print(f"{names}: Installed: {installed} in {path}, out of date. Update it with: {command}")
        else:
            print(f"{names}: Installed: {installed} in {path}")
    return 0


def _list(args: argparse.Namespace) -> int:
    console = Console(highlight=False)
    if args.what == "runs":
        show_runs(load_all(args.home), console)
    else:
        show_agents(load(_run_directory(args.home, args.id)), console)
    return 0


def _clean(args: argparse.Namespace) -> int:
    """Preview or remove completed runs and their isolated Git work."""
    runs = load_all(args.home)
    if args.id is not None:
        check_name(args.id)
        selected = [run for run in runs if run.run_id == args.id]
        if not selected:
            raise FlowError(f"No run with id {args.id!r}. See: fac list runs")
        if selected[0].result != DONE or selected[0].running:
            raise FlowError(f"Run {args.id!r} is not finished successfully; it may still be resumed")
        runs = selected

    eligible, waiting = [], []
    for run in runs:
        if run.result != DONE or run.running:
            continue
        if pending(args.home, run.run_id):
            waiting.append(run.run_id)
        else:
            eligible.append(run)

    if args.id is not None and waiting:
        raise FlowError(f"Run {args.id!r} has a pending review; answer it before cleaning the run")
    if not eligible:
        print("No completed runs to clean.")
        if waiting:
            print(f"Skipped pending reviews: {', '.join(waiting)}")
        return 0

    if not args.yes:
        print("Completed runs eligible for cleanup:")
        for run in eligible:
            print(f"  {run.run_id}  {run.flow}")
        if waiting:
            print(f"Skipped pending reviews: {', '.join(waiting)}")
        print("Preview only. Run `fac clean --yes` to remove these runs, worktrees, and local branches.")
        print("This also deletes unmerged work on the runs' local branches.")
        return 0

    for run in eligible:
        directory = args.home / "runs" / run.run_id
        lock_path = directory / "run.lock"
        with lock_path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise FlowError(f"Run {run.run_id!r} became active; leaving it in place") from exc
            current = load(directory)
            if current is None or current.result != DONE or current.running:
                raise FlowError(f"Run {run.run_id!r} is no longer finished; leaving it in place")
            journal = directory / "journal.jsonl"
            if journal.exists():
                with journal.open(encoding="utf-8") as file:
                    start = json.loads(file.readline())
            else:
                start = {}
            if start.get("isolate") and start.get("source"):
                asyncio.run(git.remove_run_worktrees(Path(start["source"]), directory, run.run_id))
            elif (directory / "worktrees").exists():
                raise FlowError(f"Cannot identify the repository for {run.run_id!r}; leaving it in place")
            shutil.rmtree(directory)
        print(f"Cleaned {run.run_id}")
    if waiting:
        print(f"Skipped pending reviews: {', '.join(waiting)}")
    return 0


def _inbox(args: argparse.Namespace) -> int:
    for ticket in pending(args.home):
        request = ticket.request
        print(shlex.join(["fac", "review", "--id", request.run_id, request.agent or request.path]))
    return 0


def _review(args: argparse.Namespace) -> int:
    tickets = pending(args.home, args.id)
    if args.agent:
        tickets = [t for t in tickets if args.agent in (t.request.path, t.request.agent)]
    if not tickets:
        print("Nothing is waiting for you.", file=sys.stderr)
        return 1

    def closed(*_):
        raise EOFError  # Closing the window must still end a sandboxed chat.

    signal.signal(signal.SIGHUP, closed)
    try:
        return review(tickets[0])
    except (EOFError, KeyboardInterrupt):
        print("\nStill pending.")
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fac", description="Run agent factories and look inside them.")
    parser.add_argument("--home", type=Path, default=default_home(), help="where runs are stored")
    parser.add_argument("--version", action="version", version=f"%(prog)s {library_version()}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, action, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(action=action)
        return command

    run = add("run", _run, "start a recipe, or continue an interrupted run")
    run.add_argument("recipe", metavar="RECIPE.PY[:FLOW]")
    run.add_argument("--id", help="name of the run (default: generated)")
    run.add_argument("--workspace", type=Path, help="git repository to work on (default: here)")
    run.add_argument("--input", action="append", default=[], metavar="NAME=VALUE")
    run.add_argument("--budget", type=float, metavar="USD", help="stop starting agents after spending this")
    run.add_argument("--budget-tokens", type=int, metavar="N", help="stop starting agents after using this many tokens")
    run.add_argument(
        "--permissions",
        choices=PERMISSIONS,
        help="what agents may do without asking: safe, only what the recipe allows (default); auto, what the agent's"
        " own automatic review accepts; unsafe, anything",
    )
    run.add_argument("--in-place", action="store_true", help="work in the directory itself, without git isolation")
    run.add_argument("--quiet", action="store_true", help="hide the progress display")

    new = add("new", _new, "start a recipe from a starter, in a new folder")
    new.add_argument("directory", nargs="?", type=Path, default=Path("factory"), help="default: factory")
    new.add_argument("--starter", default="sdlc", choices=starters(), help="default: sdlc")

    check = add("check", _check, "validate a recipe without running anything, and show its graph")
    check.add_argument("recipe", metavar="RECIPE.PY[:FLOW]")
    check.add_argument("--input", action="append", default=[], metavar="NAME=VALUE")

    resume = add("resume", _resume, "continue an unfinished run where it stopped")
    resume.add_argument("--id", help="run (default: the latest unfinished one)")
    resume.add_argument("--budget", type=float, metavar="USD", help="new limit (default: as before)")
    resume.add_argument("--budget-tokens", type=int, metavar="N", help="new token limit (default: as before)")
    resume.add_argument("--permissions", choices=PERMISSIONS, help="as for fac run (default: as before)")
    resume.add_argument("--quiet", action="store_true", help="hide the progress display")

    clean = add("clean", _clean, "remove completed runs and their Git work")
    clean.add_argument("--id", help="clean just this run (default: all completed runs)")
    clean.add_argument("--yes", action="store_true", help="remove the listed run data, worktrees, and branches")

    stop = add("stop", _stop_run, "stop a running run, as Ctrl-C in its window would; resume it later")
    stop.add_argument("--id", help="run (default: the one that is running)")
    stop.add_argument("--wait", type=float, default=60, metavar="SECONDS", help="how long to wait for it to stop")

    retry = add("retry", _retry, "run steps again on resume, such as tasks that did not finish")
    retry.add_argument(
        "steps", nargs="*", metavar="STEP", help="steps, or one task as tasks[ID], to run again (default: list them)"
    )
    retry.add_argument("--id", help="run (default: the most recent)")

    listing = add("list", _list, "list runs, or the agents of a run")
    listing.add_argument("what", choices=["runs", "agents"])
    listing.add_argument("--id", help="run (default: the latest)")

    watch = add("watch", _watch, "follow an agent live, or look back at what it did")
    watch.add_argument("agent", nargs="?", help="name from `fac list agents`, or AGENT/STAGE")
    watch.add_argument("--id", help="run (default: the latest)")
    watch.add_argument("--all", action="store_true", help="open a terminal tab for each agent as it starts")
    watch.add_argument("--linger", type=float, default=0, help=argparse.SUPPRESS)

    top = add("top", _top, "see every task of a run and what it is doing, live or afterwards")
    top.add_argument("--id", help="run (default: the latest)")

    chat = add("chat", _open_chat, "open an agent's conversation, to look into it or continue it by hand")
    chat.add_argument("agent", help="name from `fac list agents`, or AGENT/STAGE (default: its latest stage)")
    chat.add_argument("--id", help="run (default: the latest)")

    add("inbox", _inbox, "list what is waiting for you")
    skill = add("skill", _skill, "show or install the skill that teaches coding agents to write recipes")
    skill.add_argument("do", nargs="?", choices=["install"], metavar="install")
    skill.add_argument("--project", action="store_true", help="this project's skills, not your own")
    skill.add_argument(
        "--harness",
        action="append",
        choices=list(FOLDERS),
        help="the tool to install it for; repeat for more (default: update every copy, or claude if there is none)",
    )

    answer = add("review", _review, "answer a request (default: the oldest)")
    answer.add_argument("agent", nargs="?")
    answer.add_argument("--id", help="run (default: all)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    args.home = args.home.expanduser().resolve()
    try:
        return args.action(args)
    except (FlowError, SandboxError, RunActive, git.GitError, ValueError) as exc:
        print(f"fac: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
