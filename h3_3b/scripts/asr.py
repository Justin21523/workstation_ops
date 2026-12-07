#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""h3-dialogue-qc scoring (imported, CPU only) + per-sentence time windows and wavs. Resumable."""
import difflib, importlib.machinery, importlib.util, json, os, pathlib, re, subprocess, sys
sys.dont_write_bytecode = True
ld = importlib.machinery.SourceFileLoader("qc", "/mnt/c/ai_tools/agent/h3-dialogue-qc")
qc = importlib.util.module_from_spec(importlib.util.spec_from_loader("qc", ld)); ld.exec_module(qc)
from faster_whisper import WhisperModel
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b")
OUT = W / "evidence/asr.json"
SEG = W / "work/seg"; SEG.mkdir(parents=True, exist_ok=True)
out = json.loads(OUT.read_text()) if OUT.exists() else {}
model = WhisperModel(qc.MODEL, device="cpu", compute_type="int8", cpu_threads=8)
name = {"s1": "luca", "s2": "alberto"}
for r in map(json.loads, (W / "evidence/renders.jsonl").read_text().splitlines()):
    key = r["label"]
    if key in out or not r.get("video"):
        continue
    if not r["lines"]:
        raw = qc.transcribe(model, r["video"])[0]
        heard = qc.transcribe(model, r["video"], vad=True)[0]
        out[key] = {"verdict": "FAIL" if qc.norm(heard) else "PASS", "asr": heard, "asr_raw_no_vad": raw, "lines": []}
    else:
        res = qc.evaluate(model, r["candidate_id"])
        text, words, _ = qc.transcribe(model, r["video"])
        toks = [(qc.norm(w.word).replace(" ", ""), w.start, w.end) for w in words]
        exp = [(t, i) for i, (_, s) in enumerate(r["lines"]) for t in qc.norm(s).split()]
        sm = difflib.SequenceMatcher(a=[t for t, _ in exp], b=[t[0] for t in toks], autojunk=False)
        hit = {b + k: exp[a + k][1] for a, b, n in sm.get_matching_blocks() for k in range(n)}
        lines = []
        for i, (speaker, sentence) in enumerate(r["lines"]):
            idx = [j for j, si in hit.items() if si == i]
            rec = {"speaker": name[speaker], "text": sentence, "matched_words": len(idx), "words": len(qc.norm(sentence).split())}
            if idx:
                rec["start"], rec["end"] = round(float(toks[min(idx)][1]), 2), round(float(toks[max(idx)][2]), 2)
                wav = SEG / f"{key}_{i}.wav"
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", r["video"], "-ss", str(max(rec["start"] - 0.05, 0)),
                                "-to", str(rec["end"] + 0.1), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], check=True)
                rec["wav"] = str(wav)
            lines.append(rec)
        out[key] = {k: res.get(k) for k in ("verdict", "cer", "extra_chars", "asr", "speech_start_s", "speech_end_s", "audio_duration_s")}
        out[key]["lines"] = lines
    OUT.write_text(json.dumps(out, indent=1))
    print(key, out[key]["verdict"], out[key]["asr"][:120], flush=True)
print("ASR DONE", len(out))
