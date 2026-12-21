# The research recipe

The [research starter](../../src/mickro_factory/starters/research) turns a question into a cited report.
Explorers research in parallel, in layers, and after each layer an adversarial critic checks what they
found against the sources. You answer questions at the start and approve the report at the end.

```sh
fac new factory --starter research
fac run factory/factory.py --id market --budget 15
```

Run it in a git repository with at least one commit. The research is in `research/` and the answer in
`REPORT.md`, on the branch `factory/<run-id>/main`.

## Stages

| Stage | What happens | You | Writes |
| --- | --- | --- | --- |
| scope | An agent interviews you: the question, the decision it serves, sub-questions, source standards. | answer in a window | `research/BRIEF.md` |
| direct | A director updates the findings, then writes the next questions, or ends with `enough`. | | `research/layer-N/questions.md`, `research/FINDINGS.md` |
| explore | Each question is researched by its own explorer, in its own worktree, until its notes cite `SOURCES` distinct URLs (up to 3 rounds). | | `research/layer-N/<question>.md` |
| challenge | A critic, in a fresh conversation, re-opens sources, searches for counter-evidence and gives each claim a verdict. | | `research/layer-N/CHALLENGE.md` |
| report | The answer, written from the findings; every `[n]` must resolve to a source; the critic audits it (up to 3 rounds). | approve | `REPORT.md` |

```text
scope >> (direct >> each question: explore * sourced * merge >> challenge) × LAYERS
  >> report * cited * audit * approve
direct-2, direct-3 … - "enough" >> report
```

## Why layers with a critic

The design follows what is known to work in research agents:

- **Parallel explorers** with separate contexts cover more ground than one agent; Anthropic reported
  that its multi-agent research system beat a single agent by 90% on its research evaluation, at about
  15 times the tokens of a chat. So it pays for broad questions, not narrow ones.
- **Different angles** for questions in the first layer (as in Stanford's STORM) find different sources.
- **Each layer narrows**: the director asks only about what the critic showed is missing, contested or
  refuted, and stops early when nothing would change the answer. `WIDTH` shrinks with each layer.
- **The critic verifies rather than debates.** Studies of multi-agent debate find that agents talked
  into agreement often end up worse than a single agent. The critic is told to hold its position, to
  open every source it judges, and to back each verdict with a URL. Verdicts are kept in
  `research/FINDINGS.md`, so a refuted claim is never repeated.
- **Mechanical checks first.** A note without enough sources, or a report whose `[n]` doesn't resolve,
  goes back to its agent before any agent reviews it.

## Adapt it

At the top of `factory.py`:

```python
LAYERS = 3  # at most this many rounds of fan-out
WIDTH = (5, 4, 3)  # at most this many questions per layer
SOURCES = 3  # distinct URLs each explorer's notes must cite
CONCURRENCY = 4  # explorers at once
```

- `critic` is the harness of the challenge and the audit. A critic from another model family shares
  fewer blind spots with the explorers; any harness that can search the web works.
- Every agent may read the workspace and use `WebSearch` and `WebFetch`, and nothing else. To research
  documents of your own, put them in the repository and say so in `prompts/explore.md`.
- To have a person look at each layer, add a `Human` after `Challenge` in the loop.
