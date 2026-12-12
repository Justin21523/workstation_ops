#!/usr/bin/env bash
# run_stage.sh <stage 1|2> <runs-per-task> "<cli list>"   Runs engine group fast, then iq3s (t5), each CLI inside its own asciinema recording.
set -uo pipefail
ST=$1; RUNS=$2; CLIS=${3:-"opencode1 opencode2 pi-local pi-next omp-local hermes-local claude-local"}
H=/mnt/c/ai_projects/workstation_ops/coding_agent/m17; W=$H/witness; B=$H/d4/bench; mkdir -p $W
for ENG in fast iq3s; do
  /mnt/c/ai_tools/ai-launcher/engine-switch $ENG || { echo "ENGINE SWITCH REFUSED -> cannot run group $ENG"; continue; }
  sleep 5
  for C in $CLIS; do
    asciinema rec --overwrite -q -c "python3 $B/bench_run.py --stage $ST --cli $C --engine $ENG --runs $RUNS" $W/d4_s${ST}_${ENG}_${C}.cast
  done
done
/mnt/c/ai_tools/ai-launcher/engine-switch iq3s
echo "STAGE $ST DONE"
