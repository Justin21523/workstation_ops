---
description: Review the current git diff for bugs, rule violations and missing tests (no edits)
argument-hint: "[focus]"
---
Review the working-tree changes (`git diff HEAD`, plus untracked files from `git status --short`). Focus: $ARGUMENTS (if empty: correctness, tests, and the hard rules in AGENTS.md).

Report findings as a list: file:line, what is wrong, why it matters. Do not edit anything. If you find nothing, say so explicitly.
