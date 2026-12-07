"""Decode the untrimmed audio of saved H3 latents with the audio VAE on CPU (no sampling, no GPU)."""
import json, os, sqlite3, sys
os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.argv = ["decode", "--cpu"]
sys.path.insert(0, "/mnt/c/ai_tools/comfyui-next")
import torch, safetensors.torch
import numpy as np, wave
import comfy.options
comfy.options.enable_args_parsing()
import comfy.sd, comfy.utils
torch.set_num_threads(8)
W, P = "/mnt/c/ai_projects/workstation_ops/h3_3b3", "/mnt/c/ai_projects/workstation_ops/h3_3b2"
db = sqlite3.connect("file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro", uri=True)
sd, meta = comfy.utils.load_torch_file("/mnt/c/ai_models/video/minimax-h3/comfyui/vae/minimax_h3_audio_vae_fp32.safetensors", return_metadata=True)
vae = comfy.sd.VAE(sd=sd, metadata=meta)
rows = {f"{r['label']}_try{r['rerolls']}": r for r in map(json.loads, open(P + "/evidence/renders.jsonl"))}
done = {}
os.makedirs(W + "/work", exist_ok=True)
for item in json.load(open(W + "/evidence/head_check.json")):
    cid = rows[item["name"]]["candidate_id"].replace("-", "")
    latent = db.execute("select latent_path from candidates where id=?", (cid,)).fetchone()[0]
    path = latent if latent.startswith("/") else "/mnt/c/ai_tools/comfyui/output/" + latent
    t = safetensors.torch.load_file(path)
    audio = [v for v in t.values() if v.ndim >= 3 and v.shape[-2] == 2 and v.shape[-3] == 32]
    if not audio:
        sys.exit(f"keys {[(k, tuple(v.shape)) for k, v in t.items()]}")
    z = audio[0] if audio[0].ndim == 4 else audio[0][None]
    with torch.inference_mode():
        wav = vae.decode(z.float()).movedim(-1, 1)[0].float()
    rate = int(getattr(vae, "audio_sample_rate_output", getattr(vae, "audio_sample_rate", 32000)))
    done[item["name"]] = f"{W}/work/full_{item['name']}.wav"
    with wave.open(done[item["name"]], "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(rate)
        f.writeframes((np.clip(wav.mean(0).numpy(), -1, 1) * 32767).astype(np.int16).tobytes())
    print("decoded", item["name"], wav.shape, rate, flush=True)
json.dump(done, open(W + "/evidence/decoded.json", "w"), indent=1)
