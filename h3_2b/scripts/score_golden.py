#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""Score the manual (ComfyUI-UI) H3 renders with the h3-dialogue-qc method and extract prompt-format features."""
import json, re, importlib.machinery, importlib.util
import jiwer
ld = importlib.machinery.SourceFileLoader("qc", "/mnt/c/ai_tools/agent/h3-dialogue-qc")
qc = importlib.util.module_from_spec(importlib.util.spec_from_loader("qc", ld)); ld.exec_module(qc)
from faster_whisper import WhisperModel
model = WhisperModel(qc.MODEL, device="cpu", compute_type="int8", cpu_threads=8)
SFX = {"clink", "ding", "shimmer", "golden hour"}
out = []
for x in [g for g in json.load(open("evidence/golden_raw.json")) if g["workflow"]]:
    pr = json.loads(x["prompt"]); node = next(n for n in pr.values() if n["class_type"] in ("MiniMaxH3ReferenceToVideo", "MiniMaxH3ImageToVideo"))
    t = node["inputs"]["prompt"]
    if isinstance(t, list): t = next(v for v in pr[t[0]]["inputs"].values() if isinstance(v, str) and len(v) > 20)
    lines = [re.sub(r"^\[\w+\]\s*", "", d).strip() for d in re.findall(r"<d>(.*?)</d>", t, re.S)]
    src = "<d>"
    if not lines:
        src = "quotes"
        lines = [q.replace("*", "") for q in re.findall(r'["“]([^"”\n]{2,200})["”]', t) if q.strip("*!. ").lower() not in SFX]
    expected = " ".join(lines)
    text, words, dur = qc.transcribe(model, x["path"])
    ref, hyp = qc.norm(expected), qc.norm(text)
    cer = jiwer.cer(ref, hyp) if hyp else 1.0
    extra = max(0, len(hyp.replace(" ", "")) - len(ref.replace(" ", "")))
    lat = {k: n["inputs"] for k, n in pr.items() if n["class_type"] in ("BasicScheduler", "PrimitiveBoolean", "PrimitiveInt", "KSamplerSelect")}
    rec = {"file": x["path"], "expected": expected, "expected_from": src, "asr": text, "cer": round(cer, 3), "extra": extra, "verdict": qc.verdict(cer, extra),
           "duration_s": round(x["duration"], 2), "chars": len(t), "official_timeline": bool(re.search(r"Timeline:.*?\[\d", t, re.S)),
           "time_marks": len(re.findall(r"\d+(?:\.\d+)?s\s*[-–]\s*\d+(?:\.\d+)?s", t)), "words": len(ref.split()),
           "speech_share_est": round(min(len(ref.split()) * 0.32 / x["duration"], 9), 2),
           "speech_s_asr": round(sum(w.end - w.start for w in words), 2), "last_word_end_s": round(words[-1].end, 2) if words else None,
           "ref_audio": sum(k.startswith("ref_audios") for k in node["inputs"]), "node": node["class_type"],
           "mode": "CONTINUE" if any(n["class_type"] == "MiniMaxH3MotionContext" for n in pr.values()) else "START", "sampler_nodes": lat, "prompt": t}
    out.append(rec)
    print(rec["verdict"], rec["cer"], rec["extra"], rec["duration_s"], rec["mode"], rec["chars"], rec["ref_audio"], rec["time_marks"], rec["speech_share_est"], x["path"].split("/")[-1], flush=True)
    print("   EXP:", expected[:200]); print("   ASR:", text[:300]); print("   S:", lat)
json.dump(out, open("evidence/golden_scored.json", "w"), ensure_ascii=False, indent=1)
