# Sources

These skills are copied unchanged from the collections below, at the commits listed, except that
the `agents/openai.yaml` files (display metadata for another tool) were left out. Each collection is
MIT-licensed; the licence texts are in [licenses/](licenses/).

| Skill | Used by step | Collection | Commit |
| --- | --- | --- | --- |
| `grilling` | interview | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/productivity/grilling` | `61703f8f71d668e40369940cc95e0d758d02e67b` |
| `tdd` | code | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/tdd` | same |
| `codebase-design` | code (referred to by `tdd`) | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/codebase-design` | same |
| `diagnosing-bugs` | code, harden | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/diagnosing-bugs` | same |
| `code-review` | branch-review | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/code-review` | same |
| `pr` | pull-request | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/pr` (its own credits: [CREDITS.md](skills/pr/CREDITS.md)) | same |
| `verification-before-completion` | code, harden | [obra/superpowers](https://github.com/obra/superpowers) `skills/verification-before-completion` | `522986dabe61efd8bee711a6ffe30df679cf6195` |
| `shipping-and-launch` | release-plan | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) `skills/shipping-and-launch` | `57d90c8b288b6d87787e6451f24af6e095ef4488` |

Some skills were written for a person at the keyboard or for their authors' own setup, such as an
issue tracker. The step prompts in [../prompts/](../prompts/) say where the factory differs: who is
available to ask, where the spec is, and which commit a review starts from. They take precedence.

Other skills from these collections inspired the step prompts but are not installed, because they
assume a tracker or a person approving each step: `to-spec`, `to-tickets` (Matt Pocock), `writing-plans`,
the implementer and reviewer prompts of `subagent-driven-development` (superpowers), and
`planning-and-task-breakdown` (Addy Osmani).

To update, copy the skill folders again from a newer commit, read the changes, and update this table.
