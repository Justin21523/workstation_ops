#!/bin/bash
# resumable: rerun skips finished (cond, seed, set); stops at the first abnormal check (exit 2)
set -e
cd /mnt/c/ai_projects/workstation_ops/h3_2b
python3 scripts/h3_2b_lab.py s8 C6a C6b C6c C6d C6e
python3 scripts/h3_2b_lab.py S1 C0 C6
python3 scripts/h3_2b_lab.py S2 C0 C7s
python3 scripts/h3_2b_lab.py S3 C0 C7s
python3 scripts/h3_2b_lab.py S4 C7s
echo ALL_DONE
