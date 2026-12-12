#!/usr/bin/env bash
# ai-handoff "<summary>"  : write a hand-off file for claude-local after 3 failed attempts and print the command to start it.
set -uo pipefail
D=/mnt/c/ai_projects/agent_work/handoff; mkdir -p "$D"; ts=$(date +%Y%m%d_%H%M%S); proj=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P); f="$D/$(basename "$proj")_$ts.md"
{ echo "# Hand-off to claude-local ($ts)"; echo; echo "- project: $proj"; echo "- from: ${AI_SESSION:-unknown session}"; echo; echo "## Summary from the previous agent"; echo "${1:-(no summary given)}"; echo
  echo "## git state"; git -C "$proj" status --short 2>/dev/null | head -40; echo; git -C "$proj" diff --stat 2>/dev/null | tail -15
  echo; echo "## Task for you"; echo "Read the summary, reproduce the failure yourself, find the root cause, fix it minimally, and report real test output. Follow /mnt/c/ai_tools/agents/AGENTS.md."; } > "$f"
echo "hand-off written: $f"; echo "Start claude-local on it:  ai claude-local --project $proj --prompt-file $f"
