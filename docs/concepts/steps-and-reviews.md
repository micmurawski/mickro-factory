# Agent work and review

An agent turn is a `Step`: a prompt, a harness, optional input artifacts, and the files the step
must produce. A `Check`, another `Step`, or a person can review that work. The workflow describes
the review policy; mickro-factory handles feedback and repeat turns.

## A step does one job

Keep the prompt and the acceptance check clear about what counts as finished. `inputs` names the
artifacts the agent receives. `outputs` names the files it must leave behind.

```python
Spec = Step(
    "spec",
    Claude(),
    "Write a short spec for the feature.",
    inputs=["idea"],
    outputs={"spec": "SPEC.md"},
)
```

An agent can answer `done`, choose one of the step’s declared `routes`, or report that it is
`blocked`. When the step declares outputs, mickro-factory checks that those files exist and validate.
If they are missing or invalid, the step gets a limited number of repair turns before it fails.

The `session` option controls the conversation used across turns. `"resume"` keeps the same
conversation as a step is sent feedback. `"fresh"` starts a new conversation for each turn. This is
useful when the reviewer needs independent context.

## Checks return concrete feedback

A `Check` can run a shell command or a Python function. A command exits with status 0 when it passes.
Any other ordinary exit status becomes feedback for the worker. A Python check receives the
workspace and artifacts and returns a list of problems; an empty list means the check passed.

```python
Code = Step("code", Claude(), "Implement the spec.", inputs=["spec"])
Tests = Check("tests", "python -m pytest -q")
factory = Flow(Code * Tests)
```

The failed command and its output help the agent decide what to change. Commands run in the selected
sandbox and do not receive the agent harness’s login environment.

## Loops make review explicit

`worker * reviewer` means the reviewer looks at the worker’s result. If the reviewer returns
`revise`, its feedback goes to the worker and the reviewer runs again after the next attempt. The
default limit is five rounds; set one explicitly when the workflow needs a different limit.

```python
Code = Step("code", Claude(), "Implement the spec.", inputs=["spec"])
Tests = Check("tests", "pytest -q")
Review = Step("review", Claude(), "Review the changes. Ask for revisions when needed.")

factory = Flow((Code * Tests * Review).limit(4))
```

The tests run before the review. When the review asks for changes, the code agent works again, then
the tests and review run again. A loop ends with `exhausted` if it reaches its limit without
approval. Set routes for that outcome if the factory should handle exhaustion itself.

## People can approve, block, or talk

`Human("approve-spec")` adds a decision point. The run waits until the person approves, requests
changes, blocks the work, or chats with the agent. Use `fac inbox` to find pending decisions and
`fac review --id RUN-ID` to answer them.

```python
factory = Flow(Spec * Human("approve-spec") >> Code * Tests)
```

With `interactive=True`, a step becomes a conversation. It can interview you, gather missing
requirements, and then write a declared output. This differs from a review: the conversation is
part of the work itself.

## Related concepts

- [Flows and control flow](flows.md)
- [Harnesses and sandboxes](harnesses-and-sandboxes.md)
- [Bring people into the loop](../guides/people.md)
- [Test recipes without agents](../guides/testing.md)
