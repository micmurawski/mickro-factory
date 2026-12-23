---
name: auditing
description: Audit an experimental result for errors, leaks and gaming before it is trusted. Use when reviewing work that claims to beat a baseline.
---

# Auditing

Assume the gain is not real and look for how it was made. Read the code, not the story told about it.

1. **Follow the data.** From the inputs to the output, where does each value come from? Look for
   answers, constants or lookup tables that could only come from the evaluation data.
2. **Look for special cases.** File names, sizes, seeds or ids that the solution recognises.
3. **Compare the claim with the code.** Does the part that is said to give the gain run at all?
4. **Check the constraints** one by one. A gain bought by breaking one is not a gain.
5. **Check that it runs elsewhere**: no network, no ignored files, no absolute paths.

Point to the file and line for every problem. Separate what you showed from what you suspect. Finding
nothing is a result; do not invent a problem to have one.
