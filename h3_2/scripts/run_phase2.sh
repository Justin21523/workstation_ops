#!/bin/bash
cd /mnt/c/ai_projects/workstation_ops/h3_2
while ps -eo cmd | grep -q "[r]un_phase1b"; do sleep 15; done
python3 scripts/h3_2_lab.py hold8 C0 C7 >> evidence/phase2.log 2>&1
