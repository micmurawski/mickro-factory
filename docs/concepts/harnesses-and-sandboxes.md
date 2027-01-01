# Harnesses and sandboxes

A **harness** starts an agent tool and turns its response into a reply the factory can route. A
**sandbox** controls the files and network available while that agent turn or check runs. They solve
different problems: the harness speaks the tool’s protocol; the sandbox sets the execution boundary.

## Choose an agent harness

Built-in harnesses are `Claude`, `Codex`, `Antigravity`, and `OpenCode`. A `Step` names the harness
it uses. Different steps in one factory can use different tools, and the `agent()` helper can select
a harness from an environment variable.

```python
from mickro_factory import Codex, Step

Code = Step("code", Codex(), "Implement the requested change.")
```

The selected CLI must be installed, on `PATH`, and signed in before a run. Their supported
permissions, session behavior, token reporting, and pricing differ; check
[harness reference](../reference/harnesses.md) before relying on one behavior across tools.

## Pick an execution boundary

`Host()` is the default and applies no filesystem or network confinement. A sandbox can be set on
the whole `Flow`, or on one `Step` or `Check` to override that default for that unit.

| Sandbox | Platform | Boundary |
| --- | --- | --- |
| `Host()` | macOS or Linux | Runs with the current account’s normal access. |
| `Docker(image)` | macOS or Linux | Container filesystem and network configuration. |
| `Podman(image)` | Linux; macOS through a machine | Container filesystem and network configuration. |
| `Seatbelt()` | macOS | System policy constrains file and network access. |
| `Bubblewrap()` | Linux | User-space namespaces constrain file and network access. |

In confined modes, the repository history is read-only and the agent gets a conversation-specific
home. Agents receive the credentials needed by their harness; checks do not receive those agent
credentials. A container image must include the tools the agent and checks need.

## Permissions are separate from confinement

Harness permissions describe which actions the agent tool may request. A sandbox limits what a
process can reach even if the tool permits an action. For example, an agent permission may allow a
test command while a sandbox still prevents that command from reaching the network.

Start with the least access that lets the workflow complete. The [permissions guide](../guides/permissions.md)
explains each harness’s options, and the [sandbox guide](../guides/sandboxes.md) covers setup and
network modes.

## Related concepts

- [Agent work and review](steps-and-reviews.md)
- [Run agents in a sandbox](../guides/sandboxes.md)
- [Harnesses](../reference/harnesses.md)
