#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""ASR sentence time windows for the V3 clips and H3-2 C0 holdout #4 (input of mouth.py)."""
import difflib, importlib.machinery, importlib.util, json, re, sys
sys.dont_write_bytecode = True
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; sys.path.insert(0, f"{H}/scripts")
from frames import all_items, OUT
ld = importlib.machinery.SourceFileLoader("qc", "/mnt/c/ai_tools/agent/h3-dialogue-qc")
qc = importlib.util.module_from_spec(importlib.util.spec_from_loader("qc", ld)); ld.exec_module(qc)
from faster_whisper import WhisperModel
model = WhisperModel(qc.MODEL, device="cpu", compute_type="int8", cpu_threads=8)
out = {}
for r in all_items():
    if not (r["key"].startswith(("v3_V3_", "v3_V3r_")) or r["key"] == "c0_hold8_4"): continue
    speakers = ["alberto", "luca", "alberto"] if r["key"].startswith(("v3_V3_", "v3_V3r_")) else ["luca"]
    text, words, _ = qc.transcribe(model, f"{OUT}/{r['video']}")
    toks = [(qc.norm(w.word).replace(" ", ""), w.start, w.end) for w in words]
    sents = [s for s in re.split(r"(?<=[.?!])\s+", r["expected"]) if s]
    exp = [(t, i) for i, s in enumerate(sents) for t in qc.norm(s).split()]
    sm = difflib.SequenceMatcher(a=[t for t, _ in exp], b=[t[0] for t in toks], autojunk=False)
    hit = {b + k: exp[a + k][1] for a, b, n in sm.get_matching_blocks() for k in range(n)}
    lines = []
    for i, s in enumerate(sents):
        idx = [j for j, si in hit.items() if si == i]
        if idx: lines.append({"text": s, "speaker": speakers[i], "start": round(toks[min(idx)][1], 2), "end": round(toks[max(idx)][2], 2)})
    out[r["key"]] = {"video": r["video"], "asr": text, "lines": lines}
    print(r["key"], text, [(l["speaker"], l["start"], l["end"]) for l in lines], flush=True)
json.dump(out, open(f"{H}/evidence/windows.json", "w"), indent=1)
