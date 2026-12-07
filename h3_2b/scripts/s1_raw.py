#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""S1 control: raw (no VAD) transcript next to the VAD verdict."""
import importlib.machinery, importlib.util, json
ld = importlib.machinery.SourceFileLoader("qc", "/mnt/c/ai_tools/agent/h3-dialogue-qc")
qc = importlib.util.module_from_spec(importlib.util.spec_from_loader("qc", ld)); ld.exec_module(qc)
from faster_whisper import WhisperModel
m = WhisperModel(qc.MODEL, device="cpu", compute_type="int8", cpu_threads=8)
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
out = []
for l in open(f"{H}/evidence/results.jsonl"):
    r = json.loads(l)
    if r.get("type") == "render" and r["set"] == "S1":
        t = qc.transcribe(m, "/mnt/c/ai_tools/comfyui/output/" + r["video"])[0]
        out.append({"cond": r["cond"], "idx": r["idx"], "raw_no_vad": t}); print(r["cond"], r["idx"], repr(t[:100]))
json.dump(out, open(f"{H}/evidence/s1_raw.json", "w"), indent=1)
