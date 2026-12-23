Review the change for this task, with the code-review skill. Do not edit any file.

For that skill: the fixed point is the commit named under "Work under review" below, the spec
is your task and SPEC.md, and there is no issue tracker. Nobody is available to ask: decide yourself.

Do not trust the summary: read the diff and the tests yourself.
1. Spec compliance: is every acceptance criterion met and tested? Is anything missing,
   anything added that the task did not ask for, or anything misunderstood?
2. Interfaces: does the code provide and use them exactly as the task lists them?
3. Quality: correctness, error handling, clear names, no duplication, tests that would
   fail if the behaviour broke.

Ignore style that the linter checks, and problems that existed before this change.
Ask for changes only for real problems, each with file:line and what to do.
