#!/bin/bash
export PATH=/home/justin/miniconda3/envs/ai_env/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
R=/mnt/c/ai_projects/workstation_ops/m4a1c; S="424242 1001 2024 31337 777777 20261123"; X=/mnt/c/ai_tools/ops/acceptance/m4a1c_sdxl_run.py
exec >>$R/run_d.log 2>&1
echo "=== $(date +%T) start"
python3 $X nosage_euler old euler $R/euler_oldnosage old_s --drop=--use-sage-attention -- $S
python3 $X new_euler new euler $R/euler_new new_s -- $S
for smp in dpmpp_2m; do
python3 $X sage_$smp old $smp $R/${smp}_oldsage old_s -- $S
python3 $X nosage_$smp old $smp $R/${smp}_oldnosage old_s --drop=--use-sage-attention -- $S
python3 $X new_$smp new $smp $R/${smp}_new new_s -- $S
done
echo "=== $(date +%T) done"
