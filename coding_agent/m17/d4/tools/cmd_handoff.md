---
description: After 3 failed attempts on the same problem, hand the context over to claude-local
argument-hint: "<what you tried and why it failed>"
---
You have failed the same problem three times. Stop retrying. Write the hand-off by running: `ai-handoff "$ARGUMENTS"` (it records the project, git state and your summary and prints the command that starts claude-local on it).

Put in the summary: the goal, the three attempts and their exact errors, and your best guess about the root cause. Then stop and show Justin the printed command.
