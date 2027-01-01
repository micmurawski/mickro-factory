# Choose what agents may do without asking

An agent may do what its recipe allows, such as Claude's `allowed_tools`. When it wants more, an
interactive step or a chat asks you, and an unattended turn is refused. If you are asked too often, or
agents keep working around refusals, choose another mode for the run:

```sh
fac run factory.py --permissions auto       # the agent's own automatic review decides
fac resume --permissions auto               # change the mode of a run you stopped
```

From Python: `factory.run(permissions="auto")`.

| Mode | An action the recipe does not allow | Claude | Codex | Antigravity | OpenCode |
| --- | --- | --- | --- | --- | --- |
| `safe` (default) | asks you, or is refused when unattended | the recipe's `permission_mode` | the recipe's `sandbox` | the recipe's `mode` | the recipe's `permissions` |
| `auto` | is reviewed automatically: routine work runs, risky actions are stopped | `auto` | `on-request` approvals, answered by `auto_review` | `auto` | `--auto` |
| `unsafe` | runs | `bypassPermissions` | `danger-full-access`, never asks | `--dangerously-skip-permissions` | `--auto`, nothing is denied |

- **Prefer `auto`.** The review is a model's judgement, not a wall: it can be wrong in both directions,
  and it may still ask you in a conversation.
- **Use `unsafe` only in a [sandbox](sandboxes.md).** Without one, agents can run any command on your
  machine as you, and `fac` prints a note saying so. An isolated worktree does not prevent that.
- **Reviewers get the mode too.** A step that is only asked to read can then run commands that write.
  To keep an agent read-only in every mode, use `Claude(permission_mode="plan")`,
  `Codex(sandbox="read-only")`, `Antigravity(mode="plan")` or `OpenCode(agent="plan")`.
- **Finished conversations keep their mode.** After `fac resume --permissions`, new turns and a
  conversation still waiting for you use the new mode; a chat about a step that already finished uses
  the mode it ran with.

To stay in `safe` with fewer questions, add the commands your agents need to `allowed_tools`, such as
`["Bash(pytest *)", "Bash(git restore *)"]`.
