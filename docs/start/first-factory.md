# Your first factory

This walk-through builds a small factory in an empty repository: an agent writes a spec, you approve
it, and another agent implements it until the tests pass. It needs `fac` and a signed-in Claude Code
(see [Install](installation.md)). Commands marked *calls Claude* use your Claude account.

## 1. Make a repository

A run works on a branch of a git repository with at least one commit:

```sh
mkdir todo && cd todo
git init
git commit --allow-empty -m "Start"
```

## 2. One agent

Save this as `factory.py`:

```python
from mickro_factory import Claude, Flow, Step

Hello = Step("hello", Claude(), "Write hello.py that prints 'Hello, factory!'")

factory = Flow(Hello)
```

Check it, which validates the wiring and prints its graph without starting any agent:

```sh
fac check factory.py
```

Then run it (*calls Claude*):

```sh
fac run factory.py --id hello --budget 1
```

While it runs you see each step, its time and cost. `--budget 1` stops starting new agent turns once
the run has spent one dollar. The last line says how the run ended and where the work is:

```text
done  factory/hello/main
```

Your checkout is untouched. The agent worked on the branch `factory/hello/main`, in a worktree of its
own; compare it with your branch:

```sh
git diff HEAD factory/hello/main
```

## 3. Pass files between steps, and loop until the tests pass

Replace `factory.py` with:

```python
from mickro_factory import Check, Claude, Flow, Step

Spec = Step(
    "spec",
    Claude(),
    "Write a short spec for a command-line todo app in Python: add, list and done.",
    outputs={"spec": "SPEC.md"},
)
Code = Step(
    "code",
    Claude(allowed_tools=["Bash(python -m pytest *)"]),
    "Implement the spec in todo.py, with pytest tests in tests/.",
    inputs=["spec"],
)

factory = Flow(Spec >> Code * Check("tests", "python -m pytest -q"))
```

- `outputs={"spec": "SPEC.md"}` names a file `spec` must write. If it doesn't, it is asked to finish
  the job before `code` starts.
- `inputs=["spec"]` hands that file to `code`.
- `Code * Check(...)` is a loop: when the tests fail, their output goes back to the agent, for up to 5
  rounds.
- `allowed_tools` lists the commands Claude may run. It may edit files without asking.

`>>` binds less tightly than `*`, so this reads "spec, then (code until the tests pass)". Run it under a
new id (*calls Claude*):

```sh
fac check factory.py
fac run factory.py --id todo --budget 3
```

## 4. Approve the spec yourself

Put a person between the spec and the code:

```python
from mickro_factory import Check, Claude, Flow, Human, Step

Spec = Step(
    "spec",
    Claude(),
    "Write a short spec for a command-line todo app in Python: add, list and done.",
    outputs={"spec": "SPEC.md"},
)
Code = Step(
    "code",
    Claude(allowed_tools=["Bash(python -m pytest *)"]),
    "Implement the spec in todo.py, with pytest tests in tests/.",
    inputs=["spec"],
)

Approve = Human("approve-spec", "Is this what we want?")

factory = Flow(Spec * Approve >> Code * Check("tests", "python -m pytest -q"))
```

Run it with `fac run factory.py --id todo2 --budget 3` (*calls Claude*). When the spec is written, the
run waits for you. On macOS with Ghostty a terminal window opens; anywhere else, the progress display
shows the command to answer it, and so does:

```sh
fac inbox
```

```text
fac review --id todo2 spec
```

Run that command in another terminal. You see the spec's file and the changes so far, and choose:

```text
[a] approve  [b] block  [r] request changes  [c] chat  [v] view files  [d] diff  [q] quit, decide later
```

`r` asks for a description of what should change, and the spec agent works again with it. `c` reopens
the agent's conversation, so you can discuss the spec first.

## 5. Look inside

From another terminal, while the run goes on or afterwards:

```sh
fac list runs                  # every run, its state and cost
fac list agents --id todo2     # every step of the run
fac watch --id todo2 code      # what the code agent did, and does now
```

## 6. Stop and continue

Stop the run with Ctrl-C, or close the window. Continue it with:

```sh
fac resume
```

Finished steps are not repeated, and an interrupted agent continues its own conversation and checks
what it had already done.

## Next

- [Write a recipe](../guides/recipes.md): every building block and option.
- [Split work into tasks](../guides/tasks.md): a planner, and `each` task in its own worktree.
- [Test recipes without agents](../guides/testing.md): try the wiring at no cost.
