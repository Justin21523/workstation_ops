#!/mnt/c/ai_tools/rag/venv/bin/python
"""B1 (ASR CER vs script), B2 (speaker mapping), B3/B4 (rag-query timestamp + keyframe retrieval) for M14-3b."""
import sys, re, json, difflib, sqlite3, collections, os
import numpy as np
sys.path.insert(0, "/mnt/c/ai_tools/rag/ai-inbox")
from common import *
W = "/mnt/c/ai_projects/workstation_ops"; OUT = W + "/m14/m14_3b/evidence"
E2E = W + "/h3_3c2_final/previews/E2E3_6min_preview.mp4"; CLO = W + "/h3_3c_closure/previews/H3_3c_closure_preview.mp4"
db = open_state(readonly=True)

def lev(a, b):
    if not a: return len(b)
    A = np.frombuffer(a.encode("utf-32-le"), dtype=np.uint32); B = np.frombuffer(b.encode("utf-32-le"), dtype=np.uint32)
    j = np.arange(len(B) + 1); prev = j.copy()
    for i, ca in enumerate(A, 1):
        tmp = np.empty_like(prev); tmp[0] = i
        tmp[1:] = np.minimum(prev[:-1] + (B != ca), prev[1:] + 1)
        prev = np.minimum.accumulate(tmp - j) + j
    return int(prev[-1])

norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", s.lower().replace("’", "'"))).strip()
# ---------- reference: script dialogue lines
ref_lines = []
for l in open(W + "/h3_3c2_final/evidence/e2e3_script.txt", encoding="utf-8"):
    m = re.match(r"^([A-Z_]+):\s*(.*)$", l.strip())
    if not m: continue
    t = re.sub(r"\([^)]*\)", " ", m.group(2)); t = re.sub(r"\*[^*]*\*", " ", t)
    ref_lines.append({"speaker": {"LUCA": "luca", "ALBERTO": "alberto", "MARTA": "marta_test"}[m.group(1)], "text": norm(t)})
chunks = [dict(r) for r in db.execute("SELECT chunk_id, text, ts_start, ts_end, speaker FROM chunks WHERE path=? AND media_type='audio' ORDER BY ts_start", (E2E,))]
hyp_words = []                                   # (word, chunk_idx)
for ci, c in enumerate(chunks):
    for w in norm(c["text"]).split(): hyp_words.append((w, ci))
ref_words = []                                   # (word, line_idx)
for li, l in enumerate(ref_lines):
    for w in l["text"].split(): ref_words.append((w, li))
ref_text = " ".join(w for w, _ in ref_words); hyp_text = " ".join(w for w, _ in hyp_words)
cer_chars = lev(ref_text.replace(" ", ""), hyp_text.replace(" ", "")); n_ref = len(ref_text.replace(" ", ""))
B1 = {"ref_chars": n_ref, "hyp_chars": len(hyp_text.replace(" ", "")), "edit_distance": cer_chars, "CER": round(cer_chars / n_ref, 4),
      "ref_words": len(ref_words), "hyp_words": len(hyp_words), "WER": round(lev_w := 0, 4)}
# word-level WER via difflib opcodes
sm = difflib.SequenceMatcher(a=[w for w, _ in ref_words], b=[w for w, _ in hyp_words], autojunk=False)
ops = sm.get_opcodes(); err = sum(max(i2 - i1, j2 - j1) for t, i1, i2, j1, j2 in ops if t != "equal")
B1["WER"] = round(err / len(ref_words), 4); B1["script_lines"] = len(ref_lines); B1["asr_chunks"] = len(chunks)
B1["reference_note"] = "script = e2e3_script.txt dialogue lines (speaker prefix, (directions) and *actions* removed, lowercase, punctuation removed); original H3 clip QC mean_cer 0.0018 is per clip against the clip's own turn text"
# ---------- B2: speaker mapping (majority vote vs script speaker of the aligned line)
line_of_hyp = {}
for t, i1, i2, j1, j2 in ops:
    if t == "equal":
        for k in range(i2 - i1): line_of_hyp[j1 + k] = ref_words[i1 + k][1]
    elif t == "replace":
        for k in range(j2 - j1):
            line_of_hyp[j1 + k] = ref_words[min(i1 + k, i2 - 1)][1]
chunk_votes = collections.defaultdict(collections.Counter)
for hi, (w, ci) in enumerate(hyp_words):
    if hi in line_of_hyp: chunk_votes[ci][ref_lines[line_of_hyp[hi]]["speaker"]] += 1
chunk_true = {ci: v.most_common(1)[0][0] for ci, v in chunk_votes.items()}
vote = collections.defaultdict(collections.Counter)                         # pyannote label -> script speaker (duration weighted)
for ci, sp in chunk_true.items(): vote[chunks[ci]["speaker"]][sp] += chunks[ci]["ts_end"] - chunks[ci]["ts_start"]
mapping = {lab: c.most_common(1)[0][0] for lab, c in vote.items()}
ok = sum(1 for ci, sp in chunk_true.items() if mapping.get(chunks[ci]["speaker"]) == sp); n = len(chunk_true)
conf = {lab: {k: round(v, 1) for k, v in c.items()} for lab, c in vote.items()}
B2 = {"pyannote_labels": sorted(vote), "mapping_majority_vote": mapping, "segments_evaluated": n, "segments_correct": ok, "segment_accuracy": round(ok / n, 4),
      "seconds_by_label_and_true_speaker": conf, "note": "reported only; threshold for stop is <0.60 (not hit if accuracy >= 0.60)"}
# ---------- ground truth spans of script lines on the assembled timeline (from H3's own clip QC turns)
s = json.load(open(W + "/h3_3c2_final/evidence/e2e3_summary.json")); mt = s["media_trims"]; off = 0.0; gt = []
for i, m in enumerate(mt):
    if m.get("transition_from_prev") == "fade_black": off += 1 / 6
    st = m["trim_snapped"]["start_sec"]; dur = m["trim_snapped"]["end_sec"] - st
    for t in (s["clips"][i].get("final_qc") or {}).get("turns") or []:
        a, b = t["span"]; gt.append({"clip": i + 1, "speaker": t["speaker"], "text": t["text"], "start": round(off + max(0, a - st), 2), "end": round(off + min(dur, b - st), 2)})
    off += dur
json.dump(gt, open(OUT + "/B3_e2e3_groundtruth_turns.json", "w"), indent=1, ensure_ascii=False)
json.dump({"B1": B1, "B2": B2}, open(OUT + "/B1_B2_results.json", "w"), indent=1, ensure_ascii=False); print(json.dumps({"B1": B1, "B2": B2}, indent=1, ensure_ascii=False))
