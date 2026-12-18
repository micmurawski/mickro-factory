# Test recipes without agents

Two ways to try a factory without spending anything: check its wiring, and run it with scripted
agents.

## Check the wiring

```sh
fac check recipe.py                        # a recipe that needs no run inputs
fac check recipe.py --input idea="..."     # one that needs `idea`
```

`fac check` loads the recipe, validates its wiring and artifacts as a new run does before it starts,
and prints its graph as a [Mermaid](https://mermaid.js.org) flowchart on stdout, with `<flow>: ok` on
stderr. It starts no agent and creates no run. Loading the recipe executes the file, as `fac run`
does. A mistake prints `fac: ...` and exits with 2. The same from Python:

```python
factory.validate({"idea": "..."})     # raises FlowError
print(factory.to_mermaid())
```

## Run with scripted agents

`Scripted(function)` stands in for an agent. The function receives the `Turn`, may write files in
`turn.cwd`, and returns a `Reply`:

```python
import asyncio

from mickro_factory import Check, Flow, Reply, Scripted, Step


def write_code(turn):
    (turn.cwd / "add.py").write_text("def add(a, b):\n    return a + b\n")
    return Reply("done", summary="Wrote add.py")


Code = Step("code", Scripted(write_code), "Write add.py.")
factory = Flow(Code * Check("compiles", "python3 -m py_compile add.py"))

if __name__ == "__main__":
    result = asyncio.run(factory.run(isolate=False))
    print(result.status)  # done
```

Run it with `python factory.py` in an empty folder. `isolate=False` works in the folder itself, without
git; give `workspace=` a git repository and leave `isolate` on to try worktrees, `each` and `Merge`.

A scripted agent can act on what it receives:

| `Turn` field | Holds |
| --- | --- |
| `step` | The step's name. |
| `prompt` | The full prompt the agent would get. |
| `cwd` | The workspace, a `Path`. |
| `inputs` | The step's inputs, loaded: text, parsed JSON, or the task inside `each`. |
| `feedback` | The feedback of the previous round, empty in the first. |
| `outcomes` | The statuses it may return. |

It may return any of `turn.outcomes`, with `feedback`, `summary`, and for budget tests `cost_usd`,
`tokens_in` and `tokens_out`. The function may be `async`.

## Make it realistic

- **Fail first.** Return different work when `turn.feedback` is empty, to see a check send it back.
- **Approve automatically.** A `Human` waits for a person. Pass a terminal whose "person" answers at
  once; [`examples/software_factory.py`](../../examples/software_factory.py) has one (`AutoApprove`),
  and so does the project's test suite (`tests/conftest.py`).
- **No windows.** `factory.run(terminal=NoTerminal())` never opens one; answer with `fac review`.
- **Keep runs apart.** `factory.run(home=tmp_path / "home")` keeps the run's files out of
  `~/.mickro-factory`.
- **Interactive steps** need `Scripted(function, chat=[...])`: the command that stands in for the
  conversation, which receives the session id as its last argument.

`examples/software_factory.py` is a whole factory with scripted agents: requirements, approvals, a plan
with a cycle that goes back to the planner, tasks that fail a check once, merges and a final check.

```sh
python examples/software_factory.py            # approvals are answered automatically
python examples/software_factory.py --human    # approve in a terminal window
```
