#!/bin/bash
cd /mnt/c/ai_projects/workstation_ops/h3_2
while ps -eo cmd | grep -q "[h]3_2_lab.py hold8"; do sleep 15; done
python3 scripts/h3_2_lab.py ep6 C0 C7 >> evidence/phase3.log 2>&1
python3 scripts/h3_2_lab.py ep1 C0 C10 >> evidence/phase3.log 2>&1
