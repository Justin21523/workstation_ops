#!/usr/bin/env bash
# code-run adapter: code-run <this script> <repo> "<task>"  (cwd = the code-run worktree).  opencode 2.x, agent "coding" (= knowledge MCP only).
exec /mnt/c/ai_tools/opencode2/opencode2 run --standalone --agent coding --format json "$1"
