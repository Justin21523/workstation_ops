#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""Word timestamps -> one 16 kHz wav per scripted sentence (and one for unscripted words). CPU only."""
import difflib, importlib.machinery, importlib.util, json, re, subprocess, wave
from items import items, OUT
ld = importlib.machinery.SourceFileLoader("qc", "/mnt/c/ai_tools/agent/h3-dialogue-qc")
qc = importlib.util.module_from_spec(importlib.util.spec_from_loader("qc", ld)); ld.exec_module(qc)
from faster_whisper import WhisperModel
model = WhisperModel(qc.MODEL, device="cpu", compute_type="int8", cpu_threads=8)
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
SEG = "/mnt/c/ai_projects/agent_work/h3_2b/seg"


def cut(video, spans, dest):
    parts = "".join(f"[0:a]atrim={max(0, a - 0.05):.2f}:{b + 0.05:.2f},asetpts=PTS-STARTPTS[p{i}];" for i, (a, b) in enumerate(spans))
    parts += "".join(f"[p{i}]" for i in range(len(spans))) + f"concat=n={len(spans)}:v=0:a=1[o]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", video, "-filter_complex", parts, "-map", "[o]", "-ac", "1", "-ar", "16000", dest], check=True)
    return dest


out = []
for it in items():
    video = f"{OUT}/{it['video']}"
    key = f"{it['src']}_{it['set']}_{it['cond']}_{it['idx']}"
    rec = {k: it[k] for k in ("src", "set", "cond", "idx", "seed", "video", "verdict", "expected", "speakers")}
    rec["sentences"], rec["unscripted"] = [], None
    if it["expected"]:
        text, words, dur = qc.transcribe(model, video)
        toks = [(qc.norm(w.word).replace(" ", ""), w.start, w.end) for w in words]
        toks = [t for t in toks if t[0]]
        sents = [s for s in re.split(r"(?<=[.?!])\s+", it["expected"]) if s]
        exp = [(t, i) for i, s in enumerate(sents) for t in qc.norm(s).split()]
        sm = difflib.SequenceMatcher(a=[t for t, _ in exp], b=[t[0] for t in toks], autojunk=False)
        hit = {b + k: exp[a + k][1] for a, b, n in sm.get_matching_blocks() for k in range(n)}
        for i, s in enumerate(sents):
            idx = [j for j, si in hit.items() if si == i]
            n_exp = len(qc.norm(s).split())
            e = {"text": s, "speaker": it["speakers"][min(i, len(it["speakers"]) - 1)], "matched_words": len(idx), "words": n_exp}
            if idx:
                e["start"], e["end"] = round(toks[min(idx)][1], 2), round(toks[max(idx)][2], 2)
                e["wav"] = cut(video, [(e["start"], e["end"])], f"{SEG}/{key}_L{i}.wav")
            rec["sentences"].append(e)
        extra = [(a, b) for j, (_, a, b) in enumerate(toks) if j not in hit and b > a]
        if extra:
            rec["unscripted"] = {"words": [toks[j][0] for j in range(len(toks)) if j not in hit], "spans": [[round(a, 2), round(b, 2)] for a, b in extra],
                                 "seconds": round(sum(b - a for a, b in extra), 2), "wav": cut(video, extra[:40], f"{SEG}/{key}_X.wav")}
        rec["asr"] = text
    out.append(rec)
    print(len(out), key, [f"{s['matched_words']}/{s['words']}" for s in rec["sentences"]], flush=True)
    json.dump(out, open(f"{H}/evidence/segments.json", "w"), indent=1)
print("DONE", len(out))
