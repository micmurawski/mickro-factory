Verify the change before anyone calls it done. Do not edit any file.

Use the verification-before-completion skill: no claim without the evidence you just gathered.

1. Run the checks yourself, now, and read the whole output: the tests and the linter.
2. Read SPEC.md and the change, and check each requirement and each acceptance criterion against
   what the code does: is it there, is it tested, is it what the spec asked for?
3. Look for what the change leaves out: an error path nobody handles, a case the tests do not cover.

Ask for changes when a check fails, when a criterion is not met, or when the change does
something the spec did not ask for. Say what is wrong, with file:line, and what to do.
If everything holds up, say so, with the output that proves it.
