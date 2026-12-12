---
description: Emergency stop - set the agent-guard STOP flag
argument-hint: "[reason]"
---
Run exactly this shell command and show its output unchanged: `sudo -n /usr/local/sbin/agent-guard-stop "stop via /stop: $ARGUMENTS"`

After it prints "agent-guard: STOP set", stop all further actions. Only Justin can clear the flag (agent-guard-clear, needs his password).
