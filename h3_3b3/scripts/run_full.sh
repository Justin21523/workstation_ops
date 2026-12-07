#!/bin/bash
# usage: run_full.sh <label> [overlay]   (overlay arg: run tests against the overlay src)
W=/mnt/c/ai_projects/workstation_ops/h3_3b3
cd /mnt/c/ai_projects/minimax-h3-comfyui/backend
[ "$2" = overlay ] && export PYTHONPATH=$W/overlay/src
PYTHONDONTWRITEBYTECODE=1 nice -n 10 .venv/bin/python -m pytest -q -p no:cacheprovider --ignore=tests/test_t2_a_speech_delivery_intent.py --ignore=tests/test_lf2_r4t_f14g_semantic_coverage.py --ignore=tests/test_p12_9_director_plan_maps_to_prefetch_draft.py tests > $W/evidence/full_$1.log 2>&1
tail -1 $W/evidence/full_$1.log
grep -E "^(FAILED|ERROR)" $W/evidence/full_$1.log | sed 's/ - .*//' | sort > $W/evidence/full_$1.failset
wc -l < $W/evidence/full_$1.failset
