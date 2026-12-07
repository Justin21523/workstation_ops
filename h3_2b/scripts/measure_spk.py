#!/mnt/c/ai_tools/speaker_embed/venv/bin/python
"""ECAPA (spkrec-ecapa-voxceleb, local checkpoint) cosine of every sentence wav against the two character reference clips. CPU only."""
import os
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import json, subprocess, wave
import numpy as np, torch
from speechbrain.lobes.features import Fbank
from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN
from speechbrain.processing.features import InputNormalization
torch.set_num_threads(8)
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
CK = "/mnt/c/ai_models/audio/tts/speechbrain/ecapa-voxceleb/local/embedding_model.ckpt"
INP = "/mnt/c/ai_tools/comfyui/input"
REFS = {"luca": f"{INP}/h3_studio_e2a1fd8d-3870-48b8-9c25-5767413aa77e_v1_04ff20c6c4fc1a5a_luca_aud.v1.mp4", "alberto": f"{INP}/h3_2b_alberto_aud.mp4"}
feat, norm = Fbank(n_mels=80), InputNormalization(norm_type="sentence", std_norm=False)
net = ECAPA_TDNN(input_size=80, channels=[1024, 1024, 1024, 1024, 3072], kernel_sizes=[5, 3, 3, 3, 1], dilations=[1, 2, 3, 4, 1], attention_channels=128, lin_neurons=192)
net.load_state_dict(torch.load(CK, map_location="cpu", weights_only=True)); net.eval()


def read(path):
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def emb(a):
    x = torch.from_numpy(a.copy())[None]
    with torch.no_grad():
        lens = torch.ones(1)
        e = net(norm(feat(x), lens), lens)[0, 0]
    return e / e.norm()


ref, calib = {}, {}
for k, p in REFS.items():
    d = f"/mnt/c/ai_projects/agent_work/h3_2b/ref/{k}16k.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", p, "-vn", "-ac", "1", "-ar", "16000", d], check=True)
    a = read(d); ref[k] = emb(a)
    calib[f"{k}_first_half_vs_second_half"] = round(float(emb(a[:len(a) // 2]) @ emb(a[len(a) // 2:])), 3)
calib["luca_ref_vs_alberto_ref"] = round(float(ref["luca"] @ ref["alberto"]), 3)


def score(path):
    a = read(path)
    e = emb(a)
    return {"seconds": round(len(a) / 16000, 2), **{k: round(float(e @ v), 3) for k, v in ref.items()}}


data = json.load(open(f"{H}/evidence/segments.json"))
for r in data:
    for s in r["sentences"]:
        if s.get("wav"): s["sim"] = score(s["wav"])
    if r["unscripted"] and r["unscripted"]["seconds"] >= 0.5: r["unscripted"]["sim"] = score(r["unscripted"]["wav"])
json.dump({"calibration": calib, "items": data}, open(f"{H}/evidence/speaker.json", "w"), indent=1)
print(calib, "items", len(data))
