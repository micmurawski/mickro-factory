# Examples

## Runnable scripts

Complete recipes and scripts in [`examples/`](../../examples). Those that use `Claude` make real model
calls; set a budget.

| File | What it does | Calls models |
| --- | --- | --- |
| [`sdlc/`](../../src/mickro_factory/starters/sdlc) (`fac new`) | From an interview to reviewed, merged, documented code: interview, spec, plan, tasks, hardening, pull request, release. See [The SDLC recipe](../guides/sdlc.md). | yes |
| [`research/`](../../src/mickro_factory/starters/research) (`fac new --starter research`) | From a question to a cited report: an interview, layers of parallel explorers each challenged by an adversarial critic, an audited report. See [The research recipe](../guides/research.md). | yes |
| [`pull-requests/`](../../src/mickro_factory/starters/pull-requests) (`fac new --starter pull-requests`) | One pull request per task: waits for comments, answers them or changes the code, fixes failed checks and conflicts, and merges once approved. See its [README](../../src/mickro_factory/starters/pull-requests/README.md). | yes |
| [`sdlc-github-review/`](../../src/mickro_factory/starters/sdlc-github-review) (`fac new --starter sdlc-github-review`) | The SDLC recipe with a pull request for every stage, so that a team comments on and approves the spec, the plan and the code. See its [README](../../src/mickro_factory/starters/sdlc-github-review/README.md). | yes |
| [`software_factory.py`](../../examples/software_factory.py) | A whole factory with scripted agents, real git, checks, approvals and scheduling. | no |
| [`fitness_coach.py`](../../examples/fitness_coach.py) | An interactive interview in a terminal window, then a plan; with `--env-file`, both agents run in Docker. | yes |

```sh
fac run examples/sdlc/factory.py --id shop  # in this repository; elsewhere: fac new, then fac run factory/factory.py --budget 30
python examples/software_factory.py            # approvals are answered automatically
python examples/software_factory.py --human    # approve in a terminal window
python examples/fitness_coach.py               # in ~/.mickro-factory/fitness, budget $2
```

## Recipes in the README

The [README](../../README.md#examples) has short, complete recipes. Save one as `factory.py`
and run it in a git repository with `fac run factory.py`.

| Recipe | Shows | Guide |
| --- | --- | --- |
| 1. One agent | `Step`, `Flow`, the run's branch | [Your first factory](../start/first-factory.md) |
| 2. One step after another | `>>`, `outputs`, `inputs` | [Write a recipe](../guides/recipes.md) |
| 3. Work until it passes | `*` with a `Check` command, `.limit()` | [Write a recipe](../guides/recipes.md#judges-check) |
| 4. A reviewer agent | a `Step` as reviewer, chained loops | [Concepts](../concepts.md#operators) |
| 5. Checks written in Python | a `Check` function | [Write a recipe](../guides/recipes.md#judges-check) |
| 6. You approve | `Human` | [Bring people into the loop](../guides/people.md) |
| 7. Talk to an agent | `interactive=True` | [Bring people into the loop](../guides/people.md#talk-to-an-agent) |
| 8. Choose a path | `routes`, `-` | [Write a recipe](../guides/recipes.md#choose-a-path-routes) |
| 9. Many tasks at once | `TaskFile`, `each`, `Merge`, `tasks.md` | [Split work into tasks](../guides/tasks.md) |
| 10. The whole factory | everything together | [Concepts](../concepts.md) |
| 11. A complete SDLC | `examples/sdlc/`, `Pass`, `Prompts`, plugins | [The SDLC recipe](../guides/sdlc.md) |
| 12. Deep research | `examples/research/`, layers built in a loop, `Check` functions, `session="fresh"` | [The research recipe](../guides/research.md) |
| 13. R&D within a budget | `examples/venture/`, rounds built in a loop, steps done by code, a sandbox per `Check` | [The venture recipe](../guides/venture.md) |
| 14. Reusable prompts | `PromptTemplate` | [Write a recipe](../guides/recipes.md#reusable-prompts) |
| 15. Try it without agents | `Scripted`, `isolate=False` | [Test recipes without agents](../guides/testing.md) |
