#!/bin/bash
cd /mnt/c/ai_projects/workstation_ops/h3_2
while kill -0 274058 2>/dev/null; do sleep 15; done
python3 scripts/h3_2_lab.py s8 C1m C8 C9 >> evidence/phase1b.log 2>&1
