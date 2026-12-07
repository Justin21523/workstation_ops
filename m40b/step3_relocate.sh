#!/bin/bash
# M40B step 3: relocate models into the _CONTRACT.md tree (rename + compat symlink), new-tree symlinks for items kept
# in place, ai_tools/_index, service config edits (each backed up to .bak_<ts>).  Any failure -> step3_undo.sh.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b
TS=$(cat $D/step3_ts.txt)
LOG=$D/step3_relocate.log
R=/mnt/c/ai_models
T=/mnt/c/ai_tools
U=$HOME/.config/systemd/user
AM=/mnt/c/ai_tools/ai-models/ai-models
log(){ echo "$(date +%T) $*" | tee -a $LOG; }
fail(){ log "FAIL: $*  -> running step3_undo.sh"; bash $D/step3_undo.sh >> $LOG 2>&1; exit 1; }

# ---- 0. preconditions
q=$(curl -s --max-time 10 http://127.0.0.1:8188/queue)
echo "$q" | grep -q '"queue_running": \[\], "queue_pending": \[\]' || { log "ComfyUI queue not empty: $q"; exit 1; }
ai-llm stop >> $LOG 2>&1; log "ai-llm stop rc=$?"
sleep 3
for u in ai-llm-q6 ai-llm-fast ai-llm-iq3s ai-llm-iq3s-max; do
  [ "$(systemctl --user is-active $u)" = active ] && { log "$u still active"; exit 1; }
done

# ---- 1. relocate (rename + compat symlink, manifest/scan_cache paths rewritten, _manifest/relocate_log.tsv)
B=m40b_$TS
while IFS=$'\t' read -r old new; do
  [ -z "$old" ] && continue
  $AM relocate "$R/$old" "$R/$new" --batch $B >> $LOG 2>&1 || fail "relocate $old"
  log "relocated $old -> $new"
done <<'EOF'
language/llm/Qwen3.8-27B-GGUF	llm/qwen/qwen3.8-27b-1.0/gguf-ud-q6-k
language/llm/PROFILE_V/Qwen3.8-27B-int4-AutoRound	llm/qwen/qwen3.8-27b-1.0/int4-autoround
language/llm/PROFILE_V/Qwen3.8-27B-DFlash2-W4A16	llm/qwen/qwen3.8-27b-dflash2-1.0/w4a16
language/llm/Qwen3.8-Flash-Next/GSQ-RCO/IQ3_S	llm/qwen/qwen3.8-flash-next-1.0/gsq-rco-iq3-s
language/llm/Qwen3.6-35B-A3B-GGUF	vlm/qwen/qwen3.6-35b-a3b-1.0/gguf-ud-q4-k-xl
language/sentence_transformers/bge-m3	llm/embedding/bge-m3-1.0/sentence-transformers
diffusion/stable-diffusion/checkpoints/sd_xl_base_1.0.safetensors	image/sdxl/sdxl-base-1.0/single-file/sd_xl_base_1.0.safetensors
diffusion/stable-diffusion/checkpoints/illustriousXL_v01.safetensors	image/sdxl/illustrious-xl-0.1/single-file/illustriousXL_v01.safetensors
diffusion/stable-diffusion/checkpoints/ponyDiffusionV6XL_v6StartWithThisOne.safetensors	image/sdxl/pony-diffusion-v6-xl/single-file/ponyDiffusionV6XL_v6StartWithThisOne.safetensors
diffusion/stable-diffusion/checkpoints/inazuma_multichar_trial1_merged.safetensors	image/sdxl/inazuma-multichar-trial1/merged/inazuma_multichar_trial1_merged.safetensors
diffusion/stable-diffusion/stable-diffusion-xl-base-1.0	image/sdxl/sdxl-base-1.0/diffusers
video/whisper/large-v3.pt	audio/asr/whisper/whisper-large-v3/pt/large-v3.pt
vision/depth/depth_anything_v2_vits.pth	image/depth/depth-anything-v2-vits/pth/depth_anything_v2_vits.pth
vision/flow/RAFT	image/flow/raft/repo
vision/insightface/models/buffalo_l	image/face/insightface-buffalo-l/onnx
audio/voice_embedding/ecapa_voxceleb_local	audio/tts/speechbrain/ecapa-voxceleb/local
EOF

# ---- 2. RADIANCE reference symlinks -> new paths (old targets recorded for undo)
: > $D/step3_symlinks_changed.tsv
for n in Qwen3.8-27B-int4-AutoRound:llm/qwen/qwen3.8-27b-1.0/int4-autoround Qwen3.8-27B-DFlash2-W4A16:llm/qwen/qwen3.8-27b-dflash2-1.0/w4a16; do
  l=$R/language/llm/RADIANCE_R9700_REFERENCE/${n%%:*}
  printf '%s\t%s\n' "$l" "$(readlink "$l")" >> $D/step3_symlinks_changed.tsv
  ln -sfn "$R/${n#*:}" "$l" || fail "repoint $l"
done

# ---- 3. new-tree symlinks for items kept in place (recorded for undo)
: > $D/step3_symlinks_created.tsv
mk(){ mkdir -p "$(dirname "$1")"; [ -e "$1" ] || [ -L "$1" ] && fail "exists $1"; ln -s "$2" "$1" || fail "ln $1"; printf '%s\t%s\n' "$1" "$2" >> $D/step3_symlinks_created.tsv; }
mk $R/llm/qwen/qwen3.8-27b-1.0/_runtime-cache-int4-autoround $R/language/llm/PROFILE_V/cache
mk $R/llm/qwen/paiton-prod $R/language/llm/PAITON_PROD
mk $R/image/sdxl/sdxl-base-1.0/hf-cache $R/huggingface/hub/models--stabilityai--stable-diffusion-xl-base-1.0
mk $R/audio/asr/pyannote $R/audio/diarization
mk $R/lora/diffusion-lora $R/diffusion/lora
mk $R/lora/intrinsic $R/diffusion/intrinsic_loras
mk $R/audio/rvc/elio $R/audio/elio/rvc
log "new-tree symlinks: $(wc -l < $D/step3_symlinks_created.tsv)"

# ---- 4. ai_tools/_index (category symlinks; ai_tools dirs are not moved)
while IFS=$'\t' read -r cat name tgt; do
  [ -z "$cat" ] && continue
  [ -e "$tgt" ] || { log "index target missing, skip: $tgt"; continue; }
  mk $T/_index/$cat/$name "$tgt"
done <<EOF
llm	ai-llm	$T/ai-llm
llm	ai-llm-proxy	$T/ai-llm-proxy
llm	strata	$T/llm/strata
llm	strata-engine	$HOME/strata_v0145_lab/build-gfx1201/strata
llm	vllm-radiance-patches	$T/llm/vllm-radiance-patches
media	comfyui	$T/comfyui
media	comfyui-rocm	$T/comfyui-rocm
media	custom_nodes	$T/custom_nodes
audio	RVC	$T/RVC
ops	ai-models	$T/ai-models
ops	power	$T/power
ops	acceptance	$T/ops/acceptance
ops	r9700-watchdog	$T/ops/r9700-watchdog
ops	guardian	$T/ops/guardian
agents	workstation-agent	$T/workstation-agent
agents	dsh-workstation-run.sh	$T/dsh-workstation-run.sh
agents	deepseek-harness	$T/deepseek-harness-0.2.0-rc.1-4878cda
EOF

# ---- 5. service config edits (backup .bak_$TS first; list recorded for undo)
: > $D/step3_configs_edited.tsv
ed(){ f=$1; shift; cp -a "$f" "$f.bak_$TS" || fail "backup $f"; printf '%s\t%s\n' "$f" "$f.bak_$TS" >> $D/step3_configs_edited.tsv
      for kv in "$@"; do sed -i "s|${kv%%=>*}|${kv#*=>}|g" "$f" || fail "sed $f"; done; log "edited $f"; }
OQ=$R/language/llm/Qwen3.8-27B-GGUF/; NQ=$R/llm/qwen/qwen3.8-27b-1.0/gguf-ud-q6-k/
OP=/mnt/c/ai_projects/ai_workstation_migration/phase_v0_vllm_alternative_profile_2026-10-02/overlay/qwen3.6-vllm-gfx1201-launchers/patches/
OX=/mnt/c/ai_projects/ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next/strata_src/data/expert-profile.bin
OS=/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12/p12_16o/strata_src_v2
OI=$R/language/llm/Qwen3.8-Flash-Next/GSQ-RCO/IQ3_S/; NI=$R/llm/qwen/qwen3.8-flash-next-1.0/gsq-rco-iq3-s/
ed $U/ai-llm-q6.service "$OQ=>$NQ"
ed $U/ai-llm-q6.service.d/tune.conf "$OQ=>$NQ"
ed $U/ai-llm-fast.service "$R/language/llm/PROFILE_V/Qwen3.8-27B-int4-AutoRound:=>$R/llm/qwen/qwen3.8-27b-1.0/int4-autoround:" \
   "$R/language/llm/PROFILE_V/Qwen3.8-27B-DFlash2-W4A16:=>$R/llm/qwen/qwen3.8-27b-dflash2-1.0/w4a16:" "$OP=>$T/llm/vllm-radiance-patches/"
ed $U/ai-llm-iq3s.service "WorkingDirectory=$OS=>WorkingDirectory=$T/llm/strata/strata_src_v2"
ed $U/ai-llm-iq3s-max.service "WorkingDirectory=$OS=>WorkingDirectory=$T/llm/strata/strata_src_v2"
ed $T/ai-llm/strata_iq3s.json "$OI=>$NI" "$OX=>$T/llm/strata/data/expert-profile.bin" "\"cwd\": \"$OS\"=>\"cwd\": \"$T/llm/strata/strata_src_v2\""
ed $T/ai-llm/strata_iq3s_max.json "$OI=>$NI" "$OX=>$T/llm/strata/data/expert-profile.bin" "\"cwd\": \"$OS\"=>\"cwd\": \"$T/llm/strata/strata_src_v2\""
ed $U/r9700-sensor-watchdog.service "/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12/r9700_watchdog.py=>$T/ops/r9700-watchdog/r9700_watchdog.py"
ed $U/adaptive-resource-guardian.service "/mnt/c/ai_projects/ai_workstation_migration/results/ubuntu26_dual_gpu_workstation_20261010_015200/stage_f3_guardian/adaptive_resource_guardian.py=>$T/ops/guardian/adaptive_resource_guardian.py"
ed $T/power/ai-power-sweep "P12 = \"/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12\"=>P12 = \"$T/power/h3bench\""
ed $T/workstation-agent/config/llm_profiles.json "$OQ=>$NQ"
python3 -c "import json;[json.load(open(f)) for f in ['$T/ai-llm/strata_iq3s.json','$T/ai-llm/strata_iq3s_max.json','$T/workstation-agent/config/llm_profiles.json']]" || fail "json invalid after edit"
# every new path named in the edited configs must exist
for f in $(cut -f1 $D/step3_configs_edited.tsv); do
  grep -oE "(/mnt/c/ai_models/(llm|vlm)|/mnt/c/ai_tools/(llm|ops|power/h3bench))[^ \"':,\\\\]*" "$f" | sort -u | while read p; do [ -e "$p" ] || echo "MISSING $p in $f"; done
done | tee -a $LOG | grep -q MISSING && fail "missing path in edited config"
systemctl --user daemon-reload || fail "daemon-reload"
systemctl --user restart r9700-sensor-watchdog.service; sleep 5
[ "$(systemctl --user is-active r9700-sensor-watchdog.service)" = active ] || fail "watchdog not active after restart"
log "daemon-reload + watchdog restarted (active)"
log "STEP3 RELOCATE DONE"
