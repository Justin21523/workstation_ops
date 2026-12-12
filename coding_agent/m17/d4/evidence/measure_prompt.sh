#!/usr/bin/env bash
# usage: measure_prompt.sh <label> <cmd...>   run one trivial prompt, report instruction files opened + sidecar request sizes
L=$1; shift; LOG=/mnt/c/ai_tools/ai-llm/sidecar/logs/$(date +%Y%m%d).jsonl; N0=$(wc -l < $LOG)
cd /mnt/c/ai_projects/workstation_ops
if [ -n "$NOSTRACE" ]; then : > /tmp/st_$L.txt; timeout 240 "$@"; else timeout 240 strace -f -qq -e trace=openat,open,readlink -o /tmp/st_$L.txt "$@"; fi > /tmp/out_$L.txt 2>&1; rc=$?
echo "== $L rc=$rc"; grep -E 'AGENTS\.md|CLAUDE\.md|\.hermes\.md|SYSTEM\.md|APPEND_SYSTEM' /tmp/st_$L.txt | grep -v ENOENT | grep -o '"[^"]*"' | sort | uniq -c | sort -rn | head -12
tail -n +$((N0+1)) $LOG | python3 -c "
import sys,json
for l in sys.stdin:
    r=json.loads(l)
    if 'req_bytes' in r: print('  req',r['req_bytes'],'B  sys_chars',r['sys_chars'],' tools',r['n_tools'],'tools_chars',r['tools_chars'],' msgs',r['n_msgs'])
"
