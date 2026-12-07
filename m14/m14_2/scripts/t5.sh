#!/bin/bash
# T5: restart gpu-lease.service while a BATCH runs -> BATCH must be terminated cleanly, no orphans
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; MODE=$1   # restart | crash
: > $E/T5_${MODE}_log.txt; L(){ echo "$1 $(date +%s.%N)" >> $E/T5_${MODE}_log.txt; }
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T5_$MODE -- /mnt/c/ai_tools/rag/venv/bin/python $M/scripts/t2_embed_loop.py 240 > $E/T5_${MODE}_batch.log 2>&1 &
BP=$!
for i in $(seq 1 300); do grep -q "PASS 2 " $E/T5_${MODE}_batch.log 2>/dev/null && break; sleep 1; done
PG=$(pgrep -f "t2_embed_loop.py 240" | head -5 | tr '\n' ' '); echo "batch_pids_before=$PG vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" >> $E/T5_${MODE}_log.txt
nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader | grep -E "^($(echo $PG | tr ' ' '|'))," >> $E/T5_${MODE}_log.txt
DP=$(systemctl --user show -p MainPID --value gpu-lease); echo "daemon_pid_before=$DP" >> $E/T5_${MODE}_log.txt
L action_start
if [ "$MODE" = restart ]; then systemctl --user restart gpu-lease.service; else kill -9 $DP; fi
L action_returned
wait $BP; L "batch_client_exit_rc=$?"
sleep 2
echo "orphans(pgrep t2_embed_loop)=[$(pgrep -f 't2_embed_loop.py 240' | tr '\n' ' ')]" >> $E/T5_${MODE}_log.txt
echo "compute_apps_after=[$(nvidia-smi --query-compute-apps=pid,name --format=csv,noheader | grep -c python)] vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" >> $E/T5_${MODE}_log.txt
sleep 4; echo "daemon_pid_after=$(systemctl --user show -p MainPID --value gpu-lease) active=$(systemctl --user is-active gpu-lease)" >> $E/T5_${MODE}_log.txt
