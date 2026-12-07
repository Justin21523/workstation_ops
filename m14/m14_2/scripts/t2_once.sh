#!/bin/bash
# T2 run $1: BATCH embedding loop is running -> img-gen qwen-turbo real ComfyUI job -> preemption timeline
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; N=$1
bash $M/scripts/vram_sampler.sh $E/T2_run${N}_vram.csv & SP=$!
echo "run $N start $(date +%s.%N) base_vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" > $E/T2_run${N}_log.txt
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T2_run$N -- /mnt/c/ai_tools/rag/venv/bin/python $M/scripts/t2_embed_loop.py 240 > $E/T2_run${N}_batch.log 2>&1 &
BP=$!
# wait until the BATCH is really encoding (first PASS line)
for i in $(seq 1 600); do grep -q "PASS 2 " $E/T2_run${N}_batch.log 2>/dev/null && break; sleep 1; done
sleep 3
echo "batch_running_vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits) at $(date +%s.%N)" >> $E/T2_run${N}_log.txt
# independent 0.1 s queue watcher: first time the queue is non-empty after submission
( while true; do r=$(curl -s -m 1 127.0.0.1:8188/queue | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d["queue_running"])+len(d["queue_pending"]))' 2>/dev/null); if [ "${r:-0}" != "0" ]; then echo "harness_queue_nonempty $(date +%s.%N)" >> $E/T2_run${N}_log.txt; break; fi; sleep 0.1; done ) & QW=$!
echo "img_gen_submit $(date +%s.%N)" >> $E/T2_run${N}_log.txt
img-gen --engine qwen-turbo --prompt "a small lighthouse on a green cliff at sunrise, soft clouds, painterly, run $N" --seed $((7000+N)) --size 1024x1024 --out $E/T2_run${N}_img --name t2_run$N > $E/T2_run${N}_imggen.log 2>&1
echo "img_gen_rc=$? done $(date +%s.%N)" >> $E/T2_run${N}_log.txt
wait $BP; echo "batch_client_exit_rc=$? $(date +%s.%N)" >> $E/T2_run${N}_log.txt
kill $QW $SP 2>/dev/null
ls -la $E/T2_run${N}_img >> $E/T2_run${N}_log.txt 2>&1
