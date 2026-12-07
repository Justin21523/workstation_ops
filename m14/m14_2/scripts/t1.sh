#!/bin/bash
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; K=/mnt/c/ai_projects/workstation_ops/m14/m14_1
bash $M/scripts/vram_sampler.sh $E/T1_vram.csv & SP=$!
sleep 2; echo "T1 start $(date -Is) base_vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" | tee $E/T1_log.txt
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T1 -- /mnt/c/ai_tools/rag/venv/bin/python $K/workers/embed_worker.py $K/raw/job_docs_text.json $E/T1_emb_docs_text 2>&1 | tee -a $E/T1_log.txt
echo "rc=${PIPESTATUS[0]} end $(date -Is)" | tee -a $E/T1_log.txt
for i in 1 2 3 4 5 6; do sleep 1; echo "after_exit +${i}s vram=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" | tee -a $E/T1_log.txt; done
kill $SP
