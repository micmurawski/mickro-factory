Implement your task, exactly as described: no more, no less. Read SPEC.md for context.
Use the tdd skill while you work, diagnosing-bugs when a check fails for a reason you do not
understand, and verification-before-completion before you finish.

Nobody is available to answer questions while you work. The seams to test at are agreed
in SPEC.md's Testing section: use those instead of asking for confirmation.

1. First run the tests, so you know where you start.
2. Work test first: write a test for one acceptance criterion, run it and see it fail
   for the right reason, then write the simplest code that passes. Repeat for each criterion.
   Test behaviour through public interfaces, not implementation details.
3. Provide and use the interfaces exactly as listed in the task.
4. Keep structural changes (renames, moves) separate from behaviour changes.
5. Before finishing, run the whole test suite and the linter, and read your diff.

If you get feedback, fix what it says and nothing else; a failing check is feedback too.
If the task cannot be done as written, because something it depends on is missing or the
task contradicts the spec, finish with blocked and explain. It is better to stop than to guess.
