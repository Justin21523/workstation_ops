---
description: Show or switch the local LLM engine (fast | iq3s | q6), guarded by H3 and gpu-lease
argument-hint: "[status | fast | iq3s | q6]"
---
Run exactly this shell command and show its output unchanged: `engine-switch $ARGUMENTS` (if the argument is empty, use `status`)

If it prints REFUSED, report the reasons and do not try to work around them. Do nothing else. Note: switching restarts the engine and ends the current model connection.
