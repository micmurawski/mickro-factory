---
name: experimenting
description: Run one research and development experiment and record what it taught. Use when pursuing a hypothesis under a limited budget, where a clear answer matters more than a finished product.
---

# Experimenting

An experiment buys information. Choose the one whose answer would most change what to do next.

## Before

1. **Read the record.** What was tried, what was seen, what was planned next? Do not repeat it.
2. **Write the prediction down first**, with a number: "I expect X to rise from A to B, because C". A
   prediction made after the result explains anything.
3. **Pick the cheapest version** that can still prove you wrong. Try it on a small sample first.

## During

- Change one thing at a time, or you will not know what did it.
- Compare with the baseline under the same conditions: same data, same seeds.
- A surprising result is a bug until shown otherwise, good ones most of all. Check for leaked answers,
  a stale file or a wrong baseline before you believe it.
- Do not tune on noise. A gain smaller than the spread between seeds is not a gain.
- When the experiment has answered its question, stop. Keep the best solution that works.

## After

Write what you observed before what you think it means. Then the lessons, each as its own entry:

```markdown
## <what we now believe, in one sentence that stands on its own>

- Seen in: <the experiment, with its numbers>
- Holds for: <the data, sizes and settings it was tested in>
- Kind: the hypothesis failed | our implementation failed | it worked
- Try again if: <what would have to be different>
```

*Our implementation failed* and *the hypothesis failed* are different lessons. If you could not make it
work, say that; do not say it cannot work. Others will read the heading alone, so do not overstate it.
