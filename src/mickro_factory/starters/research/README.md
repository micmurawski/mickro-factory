# Deep research

A question goes in. A cited report comes out, and every claim in it has survived an adversarial critic.

```sh
fac run factory/factory.py --id market --budget 15
```

`fac new factory --starter research` copies this folder as `factory/`. Run it in a git repository with
at least one commit; a new folder works (`git init && git commit --allow-empty -m start`). The research
is written to `research/` and `REPORT.md` on the branch `factory/<run-id>/main`.

| Stage | What happens | You | Writes |
| --- | --- | --- | --- |
| scope | an agent interviews you about the question | answer | `research/BRIEF.md` |
| direct | a director turns the brief and the last challenge into questions, or says `enough` | | `research/layer-N/questions.md`, `research/FINDINGS.md` |
| explore | one explorer per question, in parallel, each in its own worktree; notes must cite enough sources | | `research/layer-N/<question>.md` |
| challenge | a critic in a fresh conversation re-opens the sources and argues against the findings | | `research/layer-N/CHALLENGE.md` |
| report | the answer, written from the findings, checked for citations, audited by the critic | approve | `REPORT.md` |

`direct`, `explore` and `challenge` repeat for up to `LAYERS` layers. Layer 1 goes wide; each later
layer asks only what the last challenge showed is missing or weak, so the critic steers the research
rather than only grading it.

## Why it is built this way

- **Fan-out for breadth.** Parallel explorers with separate contexts cover more ground than one agent,
  and asking from different angles (a sceptic, a practitioner, a regulator) finds different sources.
- **Narrowing layers.** `WIDTH` shrinks with each layer, and the director stops as soon as the brief
  is answered. Most of the value is in the first layers, and each one costs as much as the last.
- **A critic that checks, not one that debates.** Critics that only argue drift toward agreeing. This
  one must open the cited sources, search for counter-evidence and give each claim a verdict backed by
  a URL. Its verdicts are kept in `FINDINGS.md`, so a refuted claim is never repeated.
- **Checks that need no judgement.** Python checks reject notes with too few distinct sources and a
  report whose citations don't resolve, before any agent spends time reviewing them.

## Make it yours

At the top of `factory.py`:

- `LAYERS` is the most layers; `WIDTH` the most questions in each.
- `SOURCES` is how many distinct URLs each explorer's notes must cite.
- `CONCURRENCY` is how many explorers run at once.
- `HARNESS` is the tool that runs the agents: `claude`, `codex`, `antigravity` or `opencode`. The
  `MF_HARNESS` environment variable says it too.
- `critic` is the agent of the challenge and audit. One from another model family shares fewer
  blind spots with the explorers; any harness that can search the web works. To give it another
  harness, write it out: `critic = agent("challenging", harness="codex", plugin=PLUGIN,
  allowed=READS + WEB)`.

Change what an agent is told by editing its file in `prompts/`. To research a local corpus instead of
the web, put the documents in the repository and tell the explorers in `prompts/explore.md`.

## Skills

Each agent gets one skill, the one its job needs, and may not use the others. An agent told about four
skills uses none of them well.

Claude Code loads the skills in `plugin/` with `--plugin-dir`, so nothing is installed on your
machine. OpenCode reads them from the same directory, so it needs the plugin there too. The other
harnesses have no plugin: they get the skill's text in the agent's prompt instead.

| Skill | Used by |
| --- | --- |
| `sourcing`: search, judge and record sources | scope, direct, explore, report |
| `challenging`: check claims against their sources and argue the opposite | challenge, audit |
