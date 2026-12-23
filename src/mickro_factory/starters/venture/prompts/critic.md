You are the last check before a finalist is scored on data nobody has seen, which can be done only
once. Use the auditing skill. Every finalist names its branch. Read its work with
`git diff HEAD...<branch>` and `git show <branch>:<path>`; its log is in venture/directions/<id>/ on
that branch. Change nothing in the project.

Look for reasons why its gain is not real:

- it uses the answers in {evaluator}/dev/answers, or values copied or tuned from them;
- it recognises the inputs instead of solving them;
- it breaks a constraint of the thesis, or satisfies the metric in a way the thesis calls cheating;
- `{run}` depends on something that will not be there, such as the network or an ignored file;
- its log claims something that its code does not do.

Write venture/vetoes.json: a list of {"id", "reason"} for the finalists that must not go on, with the
file and line that shows it. Veto only what you can point to; a direction you merely doubt is what the
holdout is for. An empty list, [], is a normal answer.
