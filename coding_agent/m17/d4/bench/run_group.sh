#!/usr/bin/env bash
# run_group.sh <stage> <runs> <engine> "<clis>" [tasks e.g. t5]   (engine must already be active or switchable)
ST=$1; RUNS=$2; ENG=$3; CLIS=$4; TASKS=${5:-}
H=/mnt/c/ai_projects/workstation_ops/coding_agent/m17; B=$H/d4/bench
/mnt/c/ai_tools/ai-launcher/engine-switch $ENG || { echo "ENGINE SWITCH REFUSED"; exit 3; }
for C in $CLIS; do
  asciinema rec --overwrite -q -c "python3 $B/bench_run.py --stage $ST --cli $C --engine $ENG --runs $RUNS ${TASKS:+--tasks $TASKS}" $H/witness/d4_s${ST}_${ENG}_${C}${TASKS:+_$TASKS}.cast
done
echo "GROUP DONE"
