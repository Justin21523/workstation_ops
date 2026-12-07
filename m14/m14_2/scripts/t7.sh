#!/bin/bash
# T7: explicit HIGH preempts BATCH; queued BATCH is granted only after HIGH ends + cooldown
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; PY=/mnt/c/ai_tools/rag/venv/bin/python
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
bash $M/scripts/vram_sampler.sh $E/T7_vram.csv & SP=$!
L=$E/T7_log.txt; echo "start $(date +%s.%N)" > $L
gpu-lease run --class BATCH --tag m14_2_T7_batch1 -- $PY $M/scripts/t2_embed_loop.py 240 > $E/T7_batch1.log 2>&1 & BP=$!
for i in $(seq 1 600); do grep -q "PASS 2 " $E/T7_batch1.log 2>/dev/null && break; sleep 1; done
sleep 3
echo "batch_running_vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" >> $L
echo "high_submit $(date +%s.%N)" >> $L
gpu-lease run --class HIGH --tag m14_2_T7 -- $PY $M/scripts/t6_alloc2g.py 20 > $E/T7_high.log 2>&1 & HP=$!
sleep 2
echo "batch2_submit $(date +%s.%N)" >> $L
gpu-lease run --class BATCH --tag m14_2_T7_batch2 --max-wait 400 -- $PY $M/scripts/t2_embed_loop.py 20 > $E/T7_batch2.log 2>&1 & B2=$!
wait $BP; echo "batch1_client_exit_rc=$? $(date +%s.%N)" >> $L
wait $HP; echo "high_exit_rc=$? $(date +%s.%N)" >> $L
wait $B2; echo "batch2_exit_rc=$? $(date +%s.%N)" >> $L
kill $SP 2>/dev/null
