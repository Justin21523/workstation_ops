#!/usr/bin/env python3
"""M40B step 2 (read-only): relocate_plan.tsv — old | new | size_bytes | referencers | handling."""
import csv, json, os
R = "/mnt/c/ai_models"
c = json.load(open(f"{R}/_manifest/scan_cache.json"))
def size(p):
    p = os.path.realpath(p)
    return sum(e["size"] for q, e in c.items() if q == p or q.startswith(p + "/"))
MV = "mv＋留相容 symlink"; PROT = "保護資產：在新樹建 symlink 指向它"; FROZ = "唯讀凍結：原地保留，在新樹建 symlink"; HF = "HF cache 結構：原地保留"
KEEP = "已在正確 modality：原地保留（不搬）"
rows = [
 ("language/llm/Qwen3.8-27B-GGUF", "llm/qwen/qwen3.8-27b-1.0/gguf-ud-q6-k", "ai-llm-q6.service（-m）｜ai-llm-q6.service.d/tune.conf（-m）｜workstation-agent/config/llm_profiles.json｜h3 resources/llm_profiles/general.json（h3 不改，走相容 symlink）", MV),
 ("language/llm/PROFILE_V/Qwen3.8-27B-int4-AutoRound", "llm/qwen/qwen3.8-27b-1.0/int4-autoround", "ai-llm-fast.service（podman -v :/model）｜RADIANCE_R9700_REFERENCE 內 symlink（改指新路徑）", MV),
 ("language/llm/PROFILE_V/Qwen3.8-27B-DFlash2-W4A16", "llm/qwen/qwen3.8-27b-dflash2-1.0/w4a16", "ai-llm-fast.service（podman -v :/draft）｜RADIANCE_R9700_REFERENCE 內 symlink（改指新路徑）｜h3 coding_agent.json（走相容 symlink）", MV),
 ("language/llm/PROFILE_V/cache", "llm/qwen/qwen3.8-27b-1.0/int4-autoround/_runtime_cache（只建 symlink）", "ai-llm-fast.service（podman -v :/cache，可寫的 vLLM 編譯快取，非模型）", "執行期快取：原地保留，在新樹建 symlink"),
 ("language/llm/Qwen3.8-Flash-Next/GSQ-RCO/IQ3_S", "llm/qwen/qwen3.8-flash-next-1.0/gsq-rco-iq3-s", "ai_tools/ai-llm/strata_iq3s.json（--native/--ple-gguf）｜strata_iq3s_max.json（同）", MV),
 ("language/llm/Qwen3.6-35B-A3B-GGUF", "vlm/qwen/qwen3.6-35b-a3b-1.0/gguf-ud-q4-k-xl", "h3 core/config.py、integrations/runtime/service.py、production/qc_semantic_evidence.py（h3 不改，走相容 symlink）", MV),
 ("language/llm/PAITON_PROD", "llm/qwen/paiton-prod（只建 symlink）", "workstation-agent/config/llm_profiles.json（cache/work、draft、target）；cache/canonical 為 0555", FROZ),
 ("language/sentence_transformers/bge-m3", "llm/embedding/bge-m3-1.0/sentence-transformers", "M4 計畫（W4）｜language/embedding/BAAI-bge-m3 相對 symlink（鏈結仍可解析）", MV),
 ("diffusion/stable-diffusion/checkpoints/sd_xl_base_1.0.safetensors", "image/sdxl/sdxl-base-1.0/single-file/sd_xl_base_1.0.safetensors", "ComfyUI checkpoints（extra_model_paths 指舊目錄，相容 symlink 使清單名稱不變）｜保護 LoRA 的 SDXL 底模", MV),
 ("diffusion/stable-diffusion/checkpoints/illustriousXL_v01.safetensors", "image/sdxl/illustrious-xl-0.1/single-file/illustriousXL_v01.safetensors", "ComfyUI checkpoints｜保護 LoRA 的 SDXL 底模", MV),
 ("diffusion/stable-diffusion/checkpoints/ponyDiffusionV6XL_v6StartWithThisOne.safetensors", "image/sdxl/pony-diffusion-v6-xl/single-file/ponyDiffusionV6XL_v6StartWithThisOne.safetensors", "ComfyUI checkpoints｜保護 LoRA 的 SDXL 底模", MV),
 ("diffusion/stable-diffusion/checkpoints/inazuma_multichar_trial1_merged.safetensors", "image/sdxl/inazuma-multichar-trial1/merged/inazuma_multichar_trial1_merged.safetensors", "ComfyUI checkpoints｜自製合併模型（保護 LoRA 底模）", MV),
 ("diffusion/stable-diffusion/stable-diffusion-xl-base-1.0", "image/sdxl/sdxl-base-1.0/diffusers", "ComfyUI diffusers（diffusion/stable-diffusion，相容 symlink 使名稱不變）", MV),
 ("huggingface/hub/models--stabilityai--stable-diffusion-xl-base-1.0", "image/sdxl/sdxl-base-1.0/hf-cache（只建 symlink）", "HF hub cache（blobs/snapshots 相對 symlink）", HF),
 ("video/whisper/large-v3.pt", "audio/asr/whisper/whisper-large-v3/pt/large-v3.pt", "h3 QC（whisper 由 config 指定路徑；h3 不改，走相容 symlink）", MV),
 ("vision/depth/depth_anything_v2_vits.pth", "image/depth/depth-anything-v2-vits/pth/depth_anything_v2_vits.pth", "h3 QC inference_runner（走相容 symlink）", MV),
 ("vision/flow/RAFT", "image/flow/raft/repo", "h3 qc/inference_runner.py（程式庫＋權重，走相容 symlink）", MV),
 ("vision/insightface/models/buffalo_l", "image/face/insightface-buffalo-l/onnx", "h3 qc/inference_runner.py、production/model_registry.py（insightface root/models/<name> 結構由相容 symlink 保持）", MV),
 ("audio/voice_embedding/ecapa_voxceleb_local", "audio/tts/speechbrain/ecapa-voxceleb/local", "h3 QC speaker embedding（走相容 symlink）", MV),
 ("audio/diarization", "audio/asr/pyannote（只建 symlink）", "h3 config/pyannote-3.1-local.yaml、core/config.py、qc/inference_runner.py；內含 HF cache 結構", HF),
 ("video/lipsync/Wav2Lip", "（同）", "h3 QC（Wav2Lip 程式庫＋權重）", KEEP),
 ("video/lipsync/SyncNet", "（同）", "h3 QC 多處（SyncNet 程式庫＋權重）", KEEP),
 ("video/minimax-h3/comfyui", "（同）", "ComfyUI extra_model_paths minimax_h3.base_path｜H3 工作流", KEEP),
 ("audio/rvc/pretrained", "（同）", "RVC 推論相依（W3）", KEEP),
 ("diffusion/lora", "lora/sdxl、lora/ltx、lora/ltxv（symlink）", "ComfyUI loras｜protected.txt", PROT),
 ("diffusion/intrinsic_loras", "lora/intrinsic（symlink）", "ComfyUI loras｜protected.txt", PROT),
 ("audio/elio/rvc", "audio/rvc/elio（symlink）", "RVC 個人模型｜protected.txt", PROT),
 ("language/llm/RADIANCE_R9700_REFERENCE", "（同；內部 2 個 symlink 改指新路徑）", "W1 參考目錄", "原地保留；內部 symlink 改指新路徑"),
]
with open("relocate_plan.tsv", "w", newline="") as f:
    w = csv.writer(f, delimiter="\t", lineterminator="\n")
    w.writerow(["舊路徑", "新路徑", "大小_bytes", "引用者", "處理方式"])
    for o, n, ref, h in rows:
        w.writerow([f"{R}/{o}", n if n.startswith("（") else f"{R}/{n}", size(f"{R}/{o}"), ref, h])
import collections
t = collections.Counter()
for o, n, ref, h in rows: t[h] += size(f"{R}/{o}")
for k, v in t.items(): print(f"{v/2**30:8.2f} GiB  {k}")
