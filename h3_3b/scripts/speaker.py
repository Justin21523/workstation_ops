#!/mnt/c/ai_tools/speaker_embed/venv/bin/python
"""ECAPA cosine of each sentence wav against the two ORIGINAL character reference clips. CPU only.
Verdict per sentence: margin = sim(expected) - sim(other); >= 0.1 correct, <= -0.1 swapped, else undetermined."""
import os
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import json, pathlib, subprocess
import numpy as np, torch, wave
from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN
from speechbrain.processing.features import InputNormalization
from speechbrain.lobes.features import Fbank
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b")
torch.set_num_threads(8)
CK = "/mnt/c/ai_models/audio/tts/speechbrain/ecapa-voxceleb/local/embedding_model.ckpt"
feat, norm = Fbank(n_mels=80), InputNormalization(norm_type="sentence", std_norm=False)
net = ECAPA_TDNN(input_size=80, channels=[1024, 1024, 1024, 1024, 3072], kernel_sizes=[5, 3, 3, 3, 1], dilations=[1, 2, 3, 4, 1], attention_channels=128, lin_neurons=192)
net.load_state_dict(torch.load(CK, map_location="cpu", weights_only=True)); net.eval()
code = open("/mnt/c/ai_projects/workstation_ops/h3_2b/scripts/measure_spk.py").read()
exec(code[code.index("def read(path):"):code.index("ref, calib = {}, {}")])
R = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references/7b449f8a-132d-4190-b61a-2ebae5a1c39b"
ref, calib = {}, {}
(W / "work/ref").mkdir(parents=True, exist_ok=True)
for k, src in (("luca", f"{R}/luca_aud.v1.mp4"), ("alberto", f"{R}/alberto_aud.v1.mp4"),
               ("luca_short", f"{W}/derived_audio/luca_short.wav"), ("alberto_short", f"{W}/derived_audio/alberto_short.wav")):
    d = str(W / f"work/ref/{k}16k.wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "16000", d], check=True)
    a = read(d); ref[k] = emb(a)
    if not k.endswith("short"):
        calib[f"{k}_first_half_vs_second_half"] = round(float(emb(a[:len(a) // 2]) @ emb(a[len(a) // 2:])), 3)
calib["luca_vs_alberto"] = round(float(ref["luca"] @ ref["alberto"]), 3)
calib["luca_short_vs_luca"] = round(float(ref["luca_short"] @ ref["luca"]), 3)
calib["alberto_short_vs_alberto"] = round(float(ref["alberto_short"] @ ref["alberto"]), 3)
data = json.loads((W / "evidence/asr.json").read_text())
out = {"calibration": calib, "lines": {}}
for key, item in data.items():
    for i, line in enumerate(item["lines"]):
        if not line.get("wav"):
            out["lines"][f"{key}#{i}"] = {"speaker": line["speaker"], "verdict": "not_found"}
            continue
        e = emb(read(line["wav"]))
        sim = {k: round(float(e @ ref[k]), 3) for k in ("luca", "alberto")}
        other = "alberto" if line["speaker"] == "luca" else "luca"
        margin = round(sim[line["speaker"]] - sim[other], 3)
        out["lines"][f"{key}#{i}"] = {"speaker": line["speaker"], **sim, "margin": margin,
                                      "verdict": "correct" if margin >= 0.1 else "swapped" if margin <= -0.1 else "undetermined"}
(W / "evidence/speaker.json").write_text(json.dumps(out, indent=1))
print(calib, len(out["lines"]))
