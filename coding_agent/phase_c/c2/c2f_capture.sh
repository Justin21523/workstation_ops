#!/bin/bash
# C2F step 3 re-measure: real-profile tool lists as the model sees them (measuring proxy logs tool_names). claude-local / pi-local / hermes-local.
OUT=/tmp/claude-1000/s/808329054191/scratchpad/cap_c2f.txt; : > $OUT
LOG=/mnt/c/ai_tools/ai-llm-proxy/logs/$(date +%Y%m%d).jsonl
for c in claude-local pi-local hermes-local; do
  /mnt/c/ai_tools/real-desktop/real-enable $c >/dev/null
  n0=$(wc -l < $LOG 2>/dev/null || echo 0)
  case $c in
    claude-local) AI_LLM_PROXY=1 MCP_PROFILE=real REAL_DESKTOP_ACK=1 timeout 240 /mnt/c/ai_tools/ai-llm/claude-local -p "Reply with just: OK" --output-format text >/dev/null 2>&1 ;;
    pi-local) AI_LLM_PROXY=1 MCP_PROFILE=real REAL_DESKTOP_ACK=1 timeout 240 /mnt/c/ai_tools/ai-llm/pi-local -p "Reply with just: OK" >/dev/null 2>&1 ;;
    hermes-local) AI_LLM_PROXY=1 MCP_PROFILE=real REAL_DESKTOP_ACK=1 timeout 300 /mnt/c/ai_tools/ai-llm/hermes-local chat -q "Reply with just: OK" -Q >/dev/null 2>&1 ;;
  esac
  python3 - "$c" "$n0" "$LOG" >> $OUT <<'P'
import sys, json
c, n0, log = sys.argv[1], int(sys.argv[2]), sys.argv[3]
lines = open(log).read().splitlines()[n0:]
best = []
for l in lines:
    try: d = json.loads(l)
    except Exception: continue
    t = d.get("tool_names") or []
    if len(t) > len(best): best = t
print(c, len(best), json.dumps(best))
P
  /mnt/c/ai_tools/real-desktop/real-enable --off $c >/dev/null
done
echo done >> $OUT
