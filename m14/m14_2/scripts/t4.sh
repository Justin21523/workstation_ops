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
L "step3 BATCH request (embedding docs_text) in background; threshold stays above MemAvailable until the switch is audited"; T0=$(date +%s)
A=/mnt/c/ai_projects/agent_audit/gpu_lease_$(date +%Y%m%d).jsonl
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
 gpu-lease run --class BATCH --tag m14_2_T4 --max-wait 1500 -- /mnt/c/ai_tools/rag/venv/bin/python $K/workers/embed_worker.py $K/raw/job_docs_text.json $E/T4_emb > $E/T4_batch.log 2>&1 &
BP=$!
# the mem threshold (cur+3) cannot be met by iq3s (its MemAvailable ~= iq3s-max's), so after the switch is audited the threshold is
# restored by SIGHUP reload (waiting request is kept) -> grant must come AFTER llm_switch_done
DONE=""
for i in $(seq 1 180); do DONE=$(python3 - <<PY
import json
for l in open("$A"):
    d=json.loads(l)
    if d["t"]>$T0 and d["event"] in ("llm_switch_done","llm_switch_failed"): print(d["event"]); break
PY
); [ -n "$DONE" ] && break; sleep 5; done
L "audit switch result: ${DONE:-NONE_WITHIN_15MIN}"
cp $E/T4_env_original.txt $G/gpu-lease.env; systemctl --user kill -s HUP gpu-lease.service; L "threshold restored in env file + SIGHUP reload (no restart)"
wait $BP; L "batch rc=$?  profile_now=$(ai-llm status | head -1)  MemAvailable_now_GiB=$(awk '/MemAvailable/{printf "%.1f",$2/1048576}' /proc/meminfo)"
echo "T0=$T0" >> $E/T4_log.txt
step=restore; L "step4 restore threshold + services"
systemctl --user start ai-comfyui; for i in $(seq 1 60); do curl -s -m 2 127.0.0.1:8188/queue >/dev/null && break; sleep 2; done
L "restored: env_has_override=$(grep -c '^GPU_LEASE_MEM_AVAIL_GIB' $G/gpu-lease.env) comfy=$(systemctl --user is-active ai-comfyui) llm=$(ai-llm status | head -1)"
echo "NOW (Justin): sudo systemctl start h3-studio"

python3 - <<PY | tee -a $E/T4_log.txt
import json
ev=[json.loads(l) for l in open("$A") if json.loads(l)["t"]>$T0-5]
seq=[(e["event"],e["t"],{k:e.get(k) for k in ("rc","verified_profile","tag")}) for e in ev if e["event"] in ("llm_switch_start","llm_switch_done","llm_switch_failed","grant","release") and (e["event"]!="grant" or e.get("tag")=="m14_2_T4")]
for x in seq: print(x)
n=[x[0] for x in seq]; t={x[0]:x[1] for x in seq}
ok = n[:3]==["llm_switch_start","llm_switch_done","grant"] and t["grant"]>t["llm_switch_done"]
print("T4_ORDER_PASS" if ok else "T4_ORDER_FAIL")
PY
