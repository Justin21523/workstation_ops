#!/bin/bash
# usage: rvc_run.sh <out.wav>  — fixed RVC inference: elio model from the protected ai_models copy, harvest (repo rmvpe.pt does not match code), CPU (cuda path lacks libnvrtc-builtins.so.13.0), fp32
set -euo pipefail
OUT=$(realpath -m "$1")
D=/mnt/c/ai_projects/workstation_ops/m40b
M=/mnt/c/ai_models/audio/elio/rvc/elio
cd /mnt/c/ai_tools/RVC
# weight_root override so model_name resolves to the protected ai_models copy (read-only use)
export weight_root=$M
# torch>=2.6 weights_only default breaks fairseq hubert_base.pt (local file); env override only for this run
export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1
~/miniconda3/envs/audio_env/bin/python /mnt/c/ai_projects/workstation_ops/m40/rvc_seeded.py --f0up_key 7 --input_path $D/rvc_input.wav --index_path $M/added.index \
  --f0method harvest --opt_path "$OUT" --model_name model.pth --index_rate 0.8 --device cpu --filter_radius 3 \
  --resample_sr 40000 --rms_mix_rate 0.85 --protect 0.45
sha256sum "$OUT"
