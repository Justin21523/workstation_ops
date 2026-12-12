---
description: Commit only the files you changed in this task (never git add .)
argument-hint: "[message]"
---
Commit the work from this task.

1. `git status --short` and `git diff` — check there is no secret (token, password, API key, env file, weights) in the diff.
2. Stage only the files you changed, by name. Never run `git add .` or `git add -A`.
3. Commit with a short message ($ARGUMENTS if given). Do not push.
4. Show `git log --oneline -3`.
