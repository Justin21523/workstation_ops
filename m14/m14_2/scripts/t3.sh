#!/bin/bash
# T3: ComfyUI is generating (real img-gen) -> BATCH request must queue; granted only after gen end + 60 s cooldown
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; K=/mnt/c/ai_projects/workstation_ops/m14/m14_1
bash $M/scripts/vram_sampler.sh $E/T3_vram.csv & SP=$!
: > $E/T3_log.txt; L(){ echo "$1 $(date +%s.%N)" >> $E/T3_log.txt; }
L img_gen_submit
img-gen --engine qwen --n 3 --size 1536x1536 --prompt "a quiet harbor town at dusk, painterly, detailed rooftops" --seed 8100 --out $E/T3_img --name t3 > $E/T3_imggen.log 2>&1 &
IG=$!
# wait until the queue is really non-empty
for i in $(seq 1 100); do r=$(curl -s -m 1 127.0.0.1:8188/queue | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d["queue_running"])+len(d["queue_pending"]))'); [ "$r" != "0" ] && break; sleep 0.2; done
L harness_queue_nonempty
L batch_request_submit
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T3 -- /mnt/c/ai_tools/rag/venv/bin/python $K/workers/embed_worker.py $K/raw/job_docs_text.json $E/T3_emb > $E/T3_batch.log 2>&1 &
BP=$!
# independent queue-empty detector
( while true; do r=$(curl -s -m 1 127.0.0.1:8188/queue | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d["queue_running"])+len(d["queue_pending"]))'); [ "$r" = "0" ] && { L harness_queue_empty_first_seen; break; }; sleep 0.2; done ) & QW=$!
# status snapshot while it waits
sleep 5; gpu-lease status > $E/T3_status_while_waiting.txt 2>&1
wait $IG; L img_gen_exit
wait $BP; L batch_exit_rc=$?
kill $QW $SP 2>/dev/null; ls $E/T3_img >> $E/T3_log.txt
