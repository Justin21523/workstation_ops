#!/usr/bin/env bash
# M17 D1 step 3 smoke: each CLI reads, edits a file and answers, through :8082.  usage: smoke.sh <cli>
cli=$1; D=/tmp/claude-1000/s/103862085460/scratchpad/smoke_$cli; rm -rf $D; mkdir -p $D; cd $D; printf 'foo and foo\nfoo again\n' > hello.txt
T="Read the file hello.txt in the current directory, replace every 'foo' with 'bar' in that file (edit the file), then tell me the new file content."
LOG=/mnt/c/ai_tools/ai-llm/sidecar/logs/$(date +%Y%m%d).jsonl; n0=$(wc -l < $LOG)
case $cli in
 opencode) timeout 420 opencode run "$T" ;;
 pi-local) timeout 420 pi-local -p "$T" ;;
 hermes-local) timeout 420 hermes-local -z "$T" ;;
 claude-local) timeout 420 claude-local -p "$T" --permission-mode acceptEdits ;;
 omp-local) timeout 420 omp-local -p "$T" ;;
esac
echo "--- exit=$? file:"; cat hello.txt
n1=$(wc -l < $LOG); echo "--- sidecar requests during run: $((n1-n0))"; tail -n +$((n0+1)) $LOG | python3 -I -c "import sys,json,collections;c=collections.Counter();[c.update(json.loads(l).get('fixes',[])) for l in sys.stdin];print('fixes:',dict(c))"
grep -q '^bar and bar$' hello.txt && grep -q '^bar again$' hello.txt && echo "RESULT $cli PASS" || echo "RESULT $cli FAIL"
