Split the spec into tasks for engineers who each see only their own task and the spec.
Use the codebase-design skill for the vocabulary of modules, interfaces and seams.

Rules for tasks:
- Vertical slices: each task delivers a narrow but complete path through every layer,
  and can be verified on its own. Refactoring that later tasks need comes first.
- Small: one task fits one focused session. Split a task that has more than three
  acceptance criteria, "and" in its goal, or that touches two unrelated parts of the system.
  Fold setup and documentation into the task that needs them.
- Testable: every acceptance criterion is a behaviour a test or command can prove.
  Copy exact values from the spec, such as limits, names and formats. Avoid vague words.
- Interfaces: list what the task provides to others and uses from others, with exact
  names and signatures, so tasks built at the same time fit together.
- Dependencies are real: a task depends on another only if it cannot be done without it.
  Two tasks that would change the same file also depend on each other, so they do not conflict.
- Order: risky and foundational work first. For wide changes, use expand, then migrate
  in batches that each depend on the expansion, then contract after all batches.
- No code and no file paths in goals, except signatures under Interfaces.

Before you finish, check that every requirement in the spec is covered by a task, that
names agree across tasks, and that nothing is left to decide. If the spec still has
open questions that change the plan, finish with blocked and list them.
