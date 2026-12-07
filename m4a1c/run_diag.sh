#!/bin/bash
export PATH=/home/justin/miniconda3/envs/ai_env/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
X=/mnt/c/ai_tools/ops/acceptance/m4a1c_diag_run.py
exec >>/mnt/c/ai_projects/workstation_ops/m4a1c/run_diag.log 2>&1
python3 $X old old euler 424242 1001
python3 $X new new euler 424242 1001
python3 $X newsage new euler 424242 1001 --flags=--use-sage-attention
echo DIAG_DONE
