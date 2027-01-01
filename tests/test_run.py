import asyncio
import json
import shlex
import subprocess
from pathlib import Path

import pytest
from conftest import Person, step

from mickro_factory import (
    Check,
    Flow,
    FlowError,
    Human,
    MarkdownTasks,
    Merge,
    Pass,
    Reply,
    TaskFile,
    each,
    task_problems,
)
from mickro_factory.journal import Journal
from mickro_factory.git import commit_all
from mickro_factory.status import load
from mickro_factory.tasks import Task


def test_loop_feeds_back_and_separates_sessions(go):
    worker, w = step("worker")
    reviewer, r = step("reviewer", "revise", "done")
    assert go(Flow(worker * reviewer)).status == "done"
    assert w.turns[1].feedback == "feedback 1" and "feedback 1" in w.turns[1].prompt
    assert w.turns[1].resume and w.turns[0].session_id == w.turns[1].session_id
    assert not r.turns[1].resume and r.turns[0].session_id != r.turns[1].session_id
    assert "revise" in r.turns[0].outcomes and "revise" not in w.turns[0].outcomes


def test_exhausted_is_not_done_and_can_be_resumed_with_more_rounds(go):
    worker, w = step("worker")
    reviewer, r = step("reviewer", "revise", "revise", "done")
    after, later = step("after")
    flow = Flow((worker * reviewer).limit(2) >> after)
    result = go(flow)
    assert result.status == "exhausted" and "feedback 2" in result.feedback and not later.turns
    assert go(Flow((worker * reviewer).limit(3) >> after)).status == "done"
    assert (len(w.turns), len(r.turns), len(later.turns)) == (3, 3, 1)
    assert w.turns[2].resume and w.turns[2].session_id == w.turns[0].session_id


def test_outer_rejection_reenters_inner_loop(go):
    a, agent = step("a")
    tests, t = step("tests", "revise", "done", "done")
    review, _ = step("review", "revise", "done")
    assert go(Flow(a * tests * review)).status == "done"
    assert len(agent.turns) == 3 and len(t.turns) == 3
    assert len({turn.session_id for turn in agent.turns}) == 1


def test_blocked_leaves_the_loop_and_is_routed(go):
    worker, _ = step("worker", "blocked")
    reviewer, r = step("reviewer")
    helper, h = step("helper")
    loop = worker * reviewer
    assert go(Flow(loop >> Check("never", "false"), loop - "blocked" >> helper)).status == "done"
    assert not r.turns and h.turns[0].feedback == "feedback 1"


def test_flow_cycles_are_bounded(go):
    a, agent = step("a")
    check = Check("no", "echo nope; exit 1")
    result = go(Flow(a >> check, check - "revise" >> a, max_visits=3))
    assert result.status == "exhausted" and len(agent.turns) == 3 and "nope" in agent.turns[1].feedback


def test_failed_step_is_retried_on_resume_and_finished_work_is_not(go):
    def boom(turn):
        raise RuntimeError("network")

    first, f = step("first")
    second, s = step("second", boom, "done")
    flow = Flow(first >> second)
    result = go(flow)
    assert result.status == "failed" and "network" in result.feedback
    assert go(flow).status == "done"
    assert (len(f.turns), len(s.turns)) == (1, 2)
    go(flow)
    assert (len(f.turns), len(s.turns)) == (1, 2)


def test_handled_failure_is_not_retried_after_the_flow_moved_on(go):
    def boom(turn):
        raise RuntimeError("no")

    a, agent = step("a", boom)
    b, _ = step("b", "done")
    c, later = step("c", boom, "done")
    flow = Flow(a - "failed" >> b >> c)
    assert go(flow).status == "failed"
    assert go(flow).status == "done" and len(agent.turns) == 1 and len(later.turns) == 2


def test_resume_asks_again_where_it_was_blocked(go):
    worker, w = step("w", "blocked", "done")
    person = Person(lambda request: ("blocked", "wait") if len(person.seen) == 1 else ("done", ""))
    flow = Flow(worker * Human("ok"))
    assert [go(flow, terminal=person).status for _ in range(3)] == ["blocked", "blocked", "done"]
    assert (len(w.turns), len(person.seen)) == (2, 2)


def test_resume_rejects_changed_flow_or_inputs(go):
    a, _ = step("a")
    b, _ = step("b")
    go(Flow(a), {"x": 1})
    with pytest.raises(FlowError, match="different flow"):
        go(Flow(a >> b), {"x": 1})
    with pytest.raises(FlowError, match="different inputs"):
        go(Flow(a), {"x": 2})


def test_journal_survives_torn_line_and_has_one_writer(tmp_path):
    journal = Journal(tmp_path / "r")
    journal.emit("cost", path="a", usd=0.5)
    with pytest.raises(RuntimeError, match="already active"):
        Journal(tmp_path / "r")
    journal.close()
    with (tmp_path / "r/journal.jsonl").open("a") as file:
        file.write('{"kind": "co')
    journal = Journal(tmp_path / "r")
    journal.emit("cost", path="a", usd=0.5)
    journal.close()
    journal = Journal(tmp_path / "r")
    assert journal.spent == 1.0
    journal.close()


def test_only_a_really_interrupted_step_is_told_so(go):
    def killed(turn):
        raise KeyboardInterrupt

    a, first = step("a")
    b, second = step("b", killed, "done")
    with pytest.raises(KeyboardInterrupt):
        go(Flow(a >> b))
    assert go(Flow(a >> b)).status == "done"
    assert len(first.turns) == 1 and "interrupted" not in first.turns[0].prompt + second.turns[0].prompt
    assert "interrupted" in second.turns[1].prompt


def test_budget_stops_and_resumes(go):
    a, _ = step("a", Reply("done", cost_usd=2))
    b, agent = step("b")
    assert go(Flow(a >> b), budget_usd=1).status == "budget" and not agent.turns
    result = go(Flow(a >> b), budget_usd=5)
    assert result.status == "done" and result.cost_usd == 2


def test_tokens_are_counted_and_can_be_budgeted(go, capsys):
    priced, _ = step("priced", Reply("done", cost_usd=0.5, tokens_in=1000, tokens_out=200))
    unpriced, _ = step("unpriced", Reply("done", tokens_in=3000, tokens_out=800))  # dollars unknown
    last, agent = step("last")
    flow = Flow(priced >> unpriced >> last)
    assert go(flow, budget_tokens=4000).status == "budget" and not agent.turns
    assert "5.0k of 4.0k tokens" in capsys.readouterr().err
    result = go(flow, budget_tokens=10_000)
    assert (result.status, result.cost_usd, result.tokens) == ("done", 0.5, 5000)
    status = load(result.directory)
    assert (status.spent, status.tokens, status.unpriced, status.budget_tokens) == (0.5, 5000, True, 10_000)
    rows = {row.name: row for _, row in status.walk()}
    assert (rows["priced"].tokens, rows["priced"].unpriced, rows["unpriced"].unpriced) == (1200, False, True)
    assert "$0.50+ · 5.0k tok" in capsys.readouterr().err


def test_missing_command_fails_instead_of_asking_for_changes(go):
    a, agent = step("a")
    assert go(Flow(a * Check("c", "no-such-command-xyz"))).status == "failed" and len(agent.turns) == 1


def test_command_timeout_asks_for_changes(go):
    a, _ = step("a")
    assert go(Flow((a * Check("c", "sleep 30", timeout=0.2)).limit(1))).status == "exhausted"


# Task graphs


def task(id, *needs):
    return {"id": id, "goal": "g", "acceptance": ["a"], "depends_on": list(needs)}


def writes(name, data):
    def reply(turn):
        (turn.cwd / name).write_text(data if isinstance(data, str) else json.dumps(data))
        return "done"

    return reply


def test_task_problems():
    def problems(*tasks):
        return task_problems([Task(**t) for t in tasks])

    assert problems(task("a"), task("b", "a")) == []
    assert problems(task("a", "c"), task("b", "a"), task("c", "b")) == ["circular dependency: a -> c -> b -> a"]
    assert problems(task("a"), task("a"), task("b", "z")) == ["duplicate task id: a", "b depends on unknown task z"]
    assert problems() == ["no tasks were produced"]


def test_planner_repairs_an_invalid_graph(go):
    misspelt = {**task("a"), "dependson": []}
    cycle, good = [task("a", "b"), task("b", "a")], [task("a")]
    plan, p = step(
        "plan", *(writes("t.json", d) for d in ([misspelt], cycle, good)), outputs={"tasks": TaskFile("t.json")}
    )
    assert go(Flow(plan)).status == "done"
    assert "dependson" in p.turns[1].prompt and "circular dependency" in p.turns[2].prompt


TASKS_MD = """# Plan

Text before the first task is ignored.

## parser

Parse the config file.

```
## not a task
**Acceptance:** not a field
```

**Acceptance:**
- tests pass
- bad files raise
  ConfigError

**Depends on:** none

## cli
Add the command line.
**Acceptance:** --help works
**Depends on:** parser
"""


def test_markdown_tasks_read_like_json():
    tasks = MarkdownTasks()(TASKS_MD)
    assert [t["id"] for t in tasks] == ["parser", "cli"]
    assert tasks[0]["goal"].startswith("Parse the config file.\n\n```\n## not a task\n**Acceptance:** not a field")
    assert tasks[0]["acceptance"] == ["tests pass", "bad files raise ConfigError"] and tasks[0]["depends_on"] == []
    assert tasks[1] == {"id": "cli", "goal": "Add the command line.", "acceptance": ["--help works"],
                        "depends_on": ["parser"]}  # fmt: skip


def test_markdown_tasks_report_mistakes_by_task():
    class Sized(Task):
        size: int = 1

    text = "## Parser\n\n**Acceptence:**\n- x\n\n## b\n\n**Acceptance:** y\n**Size:** big\n"
    _, problems = TaskFile("t.md", Sized).read(text)
    assert problems == [
        "## Parser: unknown field **Acceptence:** (known: **Acceptance:**, **Depends on:**, **Size:**)",
        "## Parser: ids use lowercase letters, digits and dashes",
        "## Parser: missing **Acceptance:**",
        "## b: there is no goal text under the heading",
        "## b: Size: Input should be a valid integer, unable to parse string as an integer",
    ]
    assert TaskFile("t.md").read("## a\nGoal.\n**Acceptance:** ok\n**Depends on:** a\n")[1] == [
        "circular dependency: a -> a"
    ]
    assert TaskFile("t.md") == TaskFile("t.md")  # so a flow may declare it twice


def test_planner_writes_markdown_tasks_and_each_runs_them(go):
    plan, p = step("plan", writes("tasks.md", "## a\nGoal\n**Depends on:** a\n"), writes("tasks.md", TASKS_MD),
                   outputs={"tasks": TaskFile("tasks.md")})  # fmt: skip
    order = []
    body, _ = step("body", lambda t: order.append(t.inputs["task"]) or "done", inputs=["task"])
    assert go(Flow(plan >> each(body, over="tasks", isolation="shared"))).status == "done"
    assert "**Depends on:**" in p.turns[0].prompt and "## a: missing **Acceptance:**" in p.turns[1].prompt
    assert [t["id"] for t in order] == ["parser", "cli"] and order[1]["acceptance"] == ["--help works"]


def test_markdown_tasks_edited_during_review_are_read_again(go):
    plan, _ = step("plan", writes("tasks.md", TASKS_MD), outputs={"tasks": TaskFile("tasks.md")})
    order = []
    body, _ = step("body", lambda t: order.append(t.inputs["task"]["id"]) or "done", inputs=["task"])

    def answer(request):
        with open(request.files["tasks"], "a") as file:
            file.write("\n## docs\nWrite the README.\n**Acceptance:** it exists\n**Depends on:** cli\n")
        return "done", ""

    flow = Flow(plan * Human("ok") >> each(body, over="tasks", isolation="shared"))
    assert go(flow, terminal=Person(answer)).status == "done"
    assert order == ["parser", "cli", "docs"]


def test_task_directory_generates_topological_index_and_runs_tasks(go, tmp_path):
    def bad_dir(turn):
        folder = turn.cwd / "tasks"
        folder.mkdir(exist_ok=True)
        (folder / "notes.md").write_text("oops")
        (folder / "task-a.md").write_text("# Broken\nGoal\n")
        return "done"

    def good_dir(turn):
        folder = turn.cwd / "tasks"
        (folder / "notes.md").unlink()
        (folder / "task-a.md").unlink()
        (folder / "task-cli.md").write_text(
            "# Add the CLI\n\nBuild the command line.\n\n**Acceptance:**\n- --help works\n\n**Depends on:** parser\n"
        )
        (folder / "task-parser.md").write_text(
            "# Parse config\n\nParse the config file.\n\n**Acceptance:**\n- tests pass\n\n**Depends on:** none\n"
        )
        return "done"

    plan, p = step("plan", bad_dir, good_dir, outputs={"tasks": TaskFile("tasks/")})
    review, rp = step("review", inputs=["tasks"])
    order = []
    body, _ = step("body", lambda t: order.append(t.inputs["task"]) or "done", inputs=["task"])
    result = go(Flow(plan >> review >> each(body, over="tasks", isolation="shared")))
    assert result.status == "done"
    assert "task-<id>.md" in p.turns[0].prompt
    assert "unexpected entry" in p.turns[1].prompt and "missing **Acceptance:**" in p.turns[1].prompt
    assert "tasks.md and the task-*.md files" in rp.turns[0].prompt
    assert [t["id"] for t in order] == ["parser", "cli"]
    assert order[0]["title"] == "Parse config" and order[1]["title"] == "Add the CLI"

    index = (result.artifacts["tasks"].path and (Path(result.artifacts["tasks"].path) / "tasks.md")).read_text()
    assert index.index("**parser**") < index.index("**cli**")
    assert "## Depends on" in index and "`cli`: `parser`" in index


def test_task_directory_edited_during_review_regenerates_index(go):
    from mickro_factory.cli import _review_files

    def write_dir(turn):
        folder = turn.cwd / "tasks"
        folder.mkdir(exist_ok=True)
        (folder / "task-cli.md").write_text("# Add CLI\nCLI.\n**Acceptance:**\n- ok\n**Depends on:** parser\n")
        (folder / "task-parser.md").write_text("# Parse\nParse.\n**Acceptance:**\n- ok\n")
        return "done"

    plan, _ = step("plan", write_dir, outputs={"tasks": TaskFile("tasks")})
    order = []
    body, _ = step("body", lambda t: order.append(t.inputs["task"]["id"]) or "done", inputs=["task"])

    def answer(request):
        expanded = _review_files(request.files)
        assert [Path(p).name for p in expanded] == ["tasks.md", "task-cli.md", "task-parser.md"]
        (Path(request.files["tasks"]) / "task-docs.md").write_text(
            "# Docs\nWrite README.\n**Acceptance:**\n- exists\n**Depends on:** cli\n"
        )
        return "done", ""

    flow = Flow(plan * Human("ok") >> each(body, over="tasks", isolation="shared"))
    result = go(flow, terminal=Person(answer))
    assert result.status == "done" and order == ["parser", "cli", "docs"]
    index = (Path(result.artifacts["tasks"].path) / "tasks.md").read_text()
    assert "**docs** — Docs" in index and index.index("**cli**") < index.index("**docs**")


def test_dependents_of_failed_work_are_blocked_and_resume_continues(go):
    order = []

    def work(turn):
        id = turn.inputs["task"]["id"]
        order.append(id)
        return "blocked" if id == "a" and order.count("a") == 1 else "done"

    body, _ = step("body", work, inputs=["task"])
    flow = Flow(each(body, over="tasks", concurrency=3, isolation="shared"))
    tasks = [task("c", "b"), task("b", "a"), task("a"), task("free")]
    result = go(flow, {"tasks": tasks})
    assert result.status == "incomplete" and sorted(order) == ["a", "free"]
    assert "b: blocked (waiting for a)" in result.feedback and "c: blocked (waiting for b)" in result.feedback


def test_dependency_order(go):
    order = []
    body, _ = step("body", lambda t: order.append(t.inputs["task"]["id"]) or "done", inputs=["task"])
    tasks = [task("c", "a", "b"), task("b", "a"), task("a")]
    assert go(Flow(each(body, over="tasks", concurrency=3, isolation="shared")), {"tasks": tasks}).status == "done"
    assert order == ["a", "b", "c"]


def git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


def test_host_git_does_not_run_an_attribute_selected_clean_filter(repo, tmp_path):
    marker = tmp_path / "filter-ran"
    command = f"touch {shlex.quote(str(marker))}; cat"
    git(repo, "config", "filter.Hostile.clean", command)
    (repo / ".gitattributes").write_text("*.txt filter=Hostile\n")
    (repo / "payload.txt").write_text("ordinary content\n")

    asyncio.run(commit_all(repo, "save agent files"))

    assert not marker.exists()
    assert git(repo, "show", "HEAD:payload.txt") == "ordinary content\n"


def test_worktrees_conflict_is_fixed_by_worker_and_dependents_see_merged_code(go, repo):
    def work(turn):
        id = turn.inputs["task"]["id"]
        if id == "last":
            assert (turn.cwd / "base.txt").read_text() == "one two\n"
        elif "conflict" in turn.feedback:
            assert "<<<<<<<" in (turn.cwd / "base.txt").read_text()
            (turn.cwd / "base.txt").write_text("one two\n")
        else:
            (turn.cwd / "base.txt").write_text(f"{id}\n")
        return "done"

    body, _ = step("body", work, inputs=["task"])
    merge = Merge(verify="! grep -q '<<<' base.txt")
    flow = Flow(each(body * merge, over="tasks", concurrency=2))
    result = go(flow, {"tasks": [task("one"), task("two"), task("last", "one", "two")]}, workspace=repo, isolate=True)
    assert result.status == "done", result.feedback
    assert (result.workspace / "base.txt").read_text() == "one two\n"
    assert (repo / "base.txt").read_text() == "base\n" and git(repo, "status", "--porcelain") == ""
    assert git(repo, "show", f"{result.branch}:base.txt") == "one two\n"


def test_unresolved_markers_are_never_merged(go, repo):
    body, _ = step(
        "body",
        lambda t: "done" if t.feedback else writes("base.txt", t.inputs["task"]["id"])(t),
        inputs=["task"],
    )
    flow = Flow(each((body * Merge()).limit(2), over="tasks", concurrency=2))
    result = go(flow, {"tasks": [task("one"), task("two")]}, workspace=repo, isolate=True)
    assert result.status == "incomplete"
    assert "<<<" not in git(repo, "show", f"{result.branch}:base.txt")


# People


def test_human_feedback_reaches_the_agent_and_edits_are_approved(go):
    worker, w = step("w", writes("spec.md", "draft"), outputs={"spec": "spec.md"})
    reader, r = step("reader", inputs=["spec"])

    def answer(request):
        if len(person.seen) == 1:
            return "revise", "shorter please"
        # Edited while chatting, just before approving.
        with open(request.files["spec"], "w") as file:
            file.write("edited")
        return "done", ""

    person = Person(answer)
    assert go(Flow(worker * Human("ok") >> reader), terminal=person).status == "done"
    assert w.turns[1].feedback == "shorter please"
    assert r.turns[0].inputs["spec"] == "edited"


def test_invalid_edit_during_review_goes_back_to_the_worker(go):
    plan, p = step("plan", writes("t.json", [task("a")]), outputs={"tasks": TaskFile("t.json")})

    def answer(request):
        if len(person.seen) == 1:
            with open(request.files["tasks"], "w") as file:
                json.dump([task("a", "a")], file)
        return "done", ""

    person = Person(answer)
    assert go(Flow(plan * Human("ok")), terminal=person).status == "done"
    assert "circular dependency: a -> a" in p.turns[1].feedback


def test_plain_human_can_be_routed_like_any_step(go):
    worker, w = step("w")
    ok = Human("ok")
    person = Person(lambda r: ("done", "") if len(person.seen) > 1 else ("revise", "again"))
    assert go(Flow(worker >> ok, ok - "revise" >> worker), terminal=person).status == "done"
    assert w.turns[1].feedback == "again" and w.turns[1].resume


def test_pass_is_a_placeholder_that_is_done(go, tmp_path):
    before, b = step("before")
    after, a = step("after")
    result = go(Flow(before >> Pass("deploy", "deploy to staging") >> after))
    assert result.status == "done" and len(b.turns) == len(a.turns) == 1
    log = (tmp_path / "home" / "runs" / "r1" / "activity.jsonl").read_text()
    assert "Placeholder, nothing ran: deploy to staging" in log
    with pytest.raises(FlowError, match="never ends with 'revise'"):
        Flow(before >> Pass("deploy") - "revise" >> after)


def test_tasks_that_did_not_finish_are_retried_after_help(go, tmp_path, capsys):
    from mickro_factory.cli import main

    order = []

    def work(turn):
        id = turn.inputs["task"]["id"]
        order.append(id)
        return "blocked" if id == "a" and order.count("a") == 1 else "done"

    body, _ = step("body", work, inputs=["task"])
    after, later = step("after")
    tasks = each(body, over="tasks", isolation="shared")
    flow = Flow(tasks >> after, tasks - "incomplete" >> Human("help"))
    person = Person(lambda request: ("blocked", "fixed the cause, retrying"))
    inputs = {"tasks": [task("b", "a"), task("a"), task("free")]}
    home = ["--home", str(tmp_path / "home")]
    assert go(flow, inputs, terminal=person).status == "blocked"
    assert go(flow, inputs, terminal=person).status == "blocked"  # Resuming asks again; the tasks are kept.
    assert sorted(order) == ["a", "free"] and len(person.seen) == 2

    assert main([*home, "retry", "--id", "r1"]) == 0 and capsys.readouterr().out == "tasks\n"
    assert main([*home, "retry", "--id", "r1", "after"]) == 2
    assert "Steps to retry: tasks" in capsys.readouterr().err
    assert main([*home, "retry", "--id", "r1", "tasks"]) == 0
    assert go(flow, inputs, terminal=person).status == "done"
    assert sorted(order) == ["a", "a", "b", "free"] and len(person.seen) == 2 and len(later.turns) == 1
    assert main([*home, "retry", "--id", "r1"]) == 2 and "already finished" in capsys.readouterr().err


def test_a_retried_step_is_not_an_interrupted_one(tmp_path):
    journal = Journal(tmp_path)
    journal.emit("step_start", path="tasks", cause="c")
    journal.emit("step_end", path="tasks", cause="c", outcome={"status": "incomplete", "id": "o"})
    journal.emit("step_start", path="help", cause="o")
    journal.retry("tasks")
    journal.close()
    journal = Journal(tmp_path)  # As a resume reads it.
    assert journal.replay("tasks", "c") is None and not journal.interrupted("tasks", "c")
    assert journal.moved_on() == [] and journal.interrupted("help", "o")
    journal.close()


TASK_A = "# A\nDo a.\n**Acceptance:**\n- ok\n"


def test_agents_are_told_how_to_report_progress_and_reviewers_are_not(go):
    def work(turn):
        turn.report("text", "PROGRESS [x] 1: saw it")
        return "done"

    def critic(turn):
        turn.report("text", "PROGRESS [ ] 1: quoting the agent")
        return "done"

    body, worker = step("body", work, inputs=["task"])
    review, reviewer = step("review", critic, inputs=["task"])
    tasks = [{"id": "a", "goal": "g", "acceptance": ["it works"]}]
    # Inside a nested flow the task files must be written too, and resuming must cope with it.
    inner = Flow(each(body * review, over="tasks", isolation="shared"), name="inner")
    last, _ = step("last", "failed", "done")
    flow = Flow(inner >> last)
    result = go(flow, {"tasks": tasks})
    assert "PROGRESS [x] <number>" in worker.turns[0].prompt and "1. it works" in worker.turns[0].prompt
    assert "PROGRESS" not in reviewer.turns[0].prompt
    text = next((result.directory / "plans").glob("*/task-a.md")).read_text()
    assert "- [x] it works" in text and "met: it works (saw it)" in text
    assert f"- body: `{worker.turns[0].session_id}`" in text and "- review: `" in text
    assert go(flow, {"tasks": tasks}).status == "done"
    assert load(result.directory).agents[0].tasks[0].met == [1]


def test_task_files_of_an_earlier_run_do_not_join_the_new_plan(go, tmp_path):
    def write(name):
        def plan(turn):
            (turn.cwd / "tasks").mkdir(exist_ok=True)
            (turn.cwd / f"tasks/task-{name}.md").write_text(TASK_A)
            return "done"

        return plan

    def ids(*replies, run_id):
        plan, _ = step("plan", *replies, outputs={"tasks": TaskFile("tasks")})
        review, _ = step("review", "revise", "done")
        return [task["id"] for task in go(Flow(plan * review), run_id=run_id).artifacts["tasks"].load()]

    assert ids(write("a"), write("b"), run_id="r1") == ["a", "b"]  # a revision adds to its own plan
    assert ids(write("c"), "done", run_id="r2") == ["c"]
    (tmp_path / "work/tasks/tasks.md").write_text("# Mine")
    assert ids(write("d"), "done", run_id="r3") == ["c", "d"]  # without our index, these are not ours to delete


def test_one_task_runs_again_even_if_it_finished_and_so_do_its_dependents(go, tmp_path, capsys):
    from mickro_factory.cli import main

    order = []
    body, agent = step("body", lambda turn: order.append(turn.inputs["task"]["id"]) or "done", inputs=["task"])
    tasks = each(body, over="tasks", isolation="shared")
    flow = Flow(tasks >> Human("ok"))
    person = Person(lambda request: ("blocked", "not yet"))
    inputs = {"tasks": [task("b", "a"), task("a"), task("free")]}
    home = ["--home", str(tmp_path / "home")]
    assert go(flow, inputs, terminal=person).status == "blocked" and sorted(order) == ["a", "b", "free"]

    assert main([*home, "retry", "--id", "r1", "tasks[nope]"]) == 2 and "no task 'nope'" in capsys.readouterr().err
    assert main([*home, "retry", "--id", "r1", "ok[a]"]) == 2 and "not an each()" in capsys.readouterr().err
    assert main([*home, "retry", "--id", "r1", "tasks[a]"]) == 0
    assert go(flow, inputs, terminal=person).status == "blocked"
    assert sorted(order) == ["a", "a", "b", "b", "free"] and len(person.seen) == 2
    again = [turn for turn in agent.turns if turn.inputs["task"]["id"] == "a"]
    assert not again[1].resume and again[1].session_id != again[0].session_id


def test_a_finished_task_runs_again_in_its_worktree_and_merges_again(go, repo, tmp_path):
    from mickro_factory.cli import main

    runs = []

    def work(turn):
        runs.append(turn.inputs["task"]["id"])
        (turn.cwd / f"{turn.inputs['task']['id']}.txt").write_text(f"round {runs.count(turn.inputs['task']['id'])}\n")
        return "done"

    body, _ = step("body", work, inputs=["task"])
    flow = Flow(each(body * Merge(), over="tasks") >> Human("ok"))
    person = Person(lambda request: ("blocked", "not yet"))
    options = {"workspace": repo, "isolate": True, "terminal": person}
    inputs = {"tasks": [task("one"), task("two")]}
    result = go(flow, inputs, **options)
    assert result.status == "blocked" and git(repo, "show", f"{result.branch}:one.txt") == "round 1\n"
    assert main(["--home", str(tmp_path / "home"), "retry", "--id", "r1", "tasks[one]"]) == 0
    result = go(flow, inputs, **options)
    assert result.status == "blocked" and runs == ["one", "two", "one"]
    assert git(repo, "show", f"{result.branch}:one.txt") == "round 2\n"
    assert git(repo, "stash", "list") == ""
