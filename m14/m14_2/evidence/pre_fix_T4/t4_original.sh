#!/bin/bash
# T4: RAM linkage.  PREREQ (Justin, needs sudo): sudo systemctl stop h3-studio   (ai-llm's iq3s-max guard refuses while h3-studio / ComfyUI are up)
M=/mnt/c/ai_projects/workstation_ops/m14/m14_2; E=$M/evidence; K=/mnt/c/ai_projects/workstation_ops/m14/m14_1; G=/mnt/c/ai_tools/rag/gpu-lease
L(){ echo "$(date +%s.%N) $*" | tee -a $E/T4_log.txt; }
: > $E/T4_log.txt
systemctl is-active h3-studio >/dev/null 2>&1 && { echo "h3-studio still active: run sudo systemctl stop h3-studio first"; exit 1; }
cp $G/gpu-lease.env $E/T4_env_original.txt
L "step1 stop ai-comfyui (user unit; unit file untouched)"; systemctl --user stop ai-comfyui; sleep 5
L "vram_used_after_comfy_stop=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)"
L "step2 ai-llm iq3s-max"; ai-llm iq3s-max >> $E/T4_log.txt 2>&1; L "ai-llm rc=$?  $(ai-llm status | head -1)"
sleep 20
CUR=$(awk '/MemAvailable/{printf "%.1f",$2/1048576}' /proc/meminfo); L "MemAvailable_in_iq3s-max_GiB=$CUR"
THR=$(python3 -c "import math;print(math.ceil($CUR)+3)"); L "temporary threshold GPU_LEASE_MEM_AVAIL_GIB=$THR (default 20)"
echo "GPU_LEASE_MEM_AVAIL_GIB=$THR" >> $G/gpu-lease.env; systemctl --user restart gpu-lease; sleep 20
L "step3 BATCH request (embedding docs_text)"; T0=$(date +%s)
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T4 --max-wait 1200 -- /mnt/c/ai_tools/rag/venv/bin/python $K/workers/embed_worker.py $K/raw/job_docs_text.json $E/T4_emb > $E/T4_batch.log 2>&1
L "batch rc=$?  profile_now=$(ai-llm status | head -1)  MemAvailable_now_GiB=$(awk '/MemAvailable/{printf "%.1f",$2/1048576}' /proc/meminfo)"
echo "T0=$T0" >> $E/T4_log.txt
step=restore; L "step4 restore threshold + services"
cp $E/T4_env_original.txt $G/gpu-lease.env; systemctl --user restart gpu-lease
systemctl --user start ai-comfyui; for i in $(seq 1 60); do curl -s -m 2 127.0.0.1:8188/queue >/dev/null && break; sleep 2; done
L "restored: env_has_override=$(grep -c '^GPU_LEASE_MEM_AVAIL_GIB' $G/gpu-lease.env) comfy=$(systemctl --user is-active ai-comfyui) llm=$(ai-llm status | head -1)"
echo "NOW (Justin): sudo systemctl start h3-studio"
