#!/mnt/c/ai_tools/rag/venv/bin/python
"""M14-5 step 2B (read-only): evaluate voiceprint naming vs script-aligned gold (same gold as M14-3b B2) and closure turn gold; writes evidence/speaker_eval.json"""
import sys, re, json, difflib, collections
W = "/mnt/c/ai_projects/workstation_ops"; EV = W + "/m14/m14_5/evidence"
E2E = W + "/h3_3c2_final/previews/E2E3_6min_preview.mp4"; CLO = W + "/h3_3c_closure/previews/H3_3c_closure_preview.mp4"
rows = json.load(open(EV + "/audio_chunks_before.json")); vp = json.load(open(EV + "/speaker_embed_results.json"))["results"]
norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", s.lower().replace("’", "'"))).strip()
ref_lines = []
for l in open(W + "/h3_3c2_final/evidence/e2e3_script.txt", encoding="utf-8"):
    m = re.match(r"^([A-Z_]+):\s*(.*)$", l.strip())
    if not m: continue
    t = re.sub(r"\([^)]*\)", " ", m.group(2)); t = re.sub(r"\*[^*]*\*", " ", t)
    ref_lines.append({"speaker": {"LUCA": "luca", "ALBERTO": "alberto", "MARTA": "marta_test"}[m.group(1)], "text": norm(t)})
ch = [r for r in rows if r["file_path"] == E2E]
hyp = [(w, ci) for ci, c in enumerate(ch) for w in norm(c["caption_or_text"]).split()]
ref = [(w, li) for li, l in enumerate(ref_lines) for w in l["text"].split()]
ops = difflib.SequenceMatcher(a=[w for w, _ in ref], b=[w for w, _ in hyp], autojunk=False).get_opcodes()
lo = {}
for t, i1, i2, j1, j2 in ops:
    if t == "equal":
        for k in range(i2 - i1): lo[j1 + k] = ref[i1 + k][1]
    elif t == "replace":
        for k in range(j2 - j1): lo[j1 + k] = ref[min(i1 + k, i2 - 1)][1]
votes = collections.defaultdict(collections.Counter)
for hi, (w, ci) in enumerate(hyp):
    if hi in lo: votes[ci][ref_lines[lo[hi]]["speaker"]] += 1
gold = {ch[ci]["chunk_id"]: v.most_common(1)[0][0] for ci, v in votes.items()}          # same 97-segment gold as B2
n = len(gold)
named_vp = {cid: vp[cid]["closest"] for cid in gold if vp[cid]["verdict"] == "confident"}
ok_vp = sum(1 for cid, s in named_vp.items() if gold[cid] == s)
# cluster mapping learned only from voiceprint-confident segments (no gold used): pyannote label -> {character: seconds}
byc = collections.defaultdict(collections.Counter)
lab = {c["chunk_id"]: c["speaker_id"] for c in ch}
for cid, s in named_vp.items(): byc[lab[cid]][s] += vp[cid]["seconds"]
cmap = {l: (c.most_common(1)[0][0], c.most_common(1)[0][1] / sum(c.values())) for l, c in byc.items()}
hy = {}
for cid in gold:
    if cid in named_vp: hy[cid] = (named_vp[cid], "voiceprint")
    elif vp[cid]["verdict"] == "too_short" and lab[cid] in cmap and cmap[lab[cid]][1] >= 0.9: hy[cid] = (cmap[lab[cid]][0], "cluster")
ok_h = sum(1 for cid, (s, _) in hy.items() if gold[cid] == s)
short_ok = sum(1 for cid, (s, m) in hy.items() if m == "cluster" and gold[cid] == s); short_n = sum(1 for _, (s, m) in hy.items() if m == "cluster")
pyan_ok = None
E = {"segments_evaluated": n, "threshold": json.load(open(EV + "/speaker_embed_results.json"))["margin_threshold"],
     "voiceprint_only": {"named": len(named_vp), "correct": ok_vp, "precision_of_named": round(ok_vp / max(1, len(named_vp)), 4), "coverage": round(len(named_vp) / n, 4), "strict_accuracy_unnamed_counted_wrong": round(ok_vp / n, 4)},
     "voiceprint_plus_cluster_for_short": {"named": len(hy), "correct": ok_h, "precision_of_named": round(ok_h / max(1, len(hy)), 4), "coverage": round(len(hy) / n, 4), "strict_accuracy": round(ok_h / n, 4),
                                           "cluster_named_short_segments": short_n, "cluster_named_correct": short_ok},
     "cluster_map_from_voiceprint": {k: [v[0], round(v[1], 3)] for k, v in cmap.items()}, "m14_3b_B2_baseline": 0.9175,
     "confusion_voiceprint_named": collections.Counter(f"{gold[c]}->{s}" for c, s in named_vp.items())}
E["confusion_voiceprint_named"] = dict(E["confusion_voiceprint_named"])
# closure: four chunks; list voiceprint verdicts with text
E["closure"] = [{"t": [round(c["timestamp_start"], 2), round(c["timestamp_end"], 2)], "text": c["caption_or_text"][:60], "pyannote": c["speaker_id"], **{k: vp[c["chunk_id"]].get(k) for k in ("seconds", "verdict", "closest", "margin", "similarity")}} for c in rows if c["file_path"] == CLO]
json.dump({"gold": gold, "hybrid": {k: list(v) for k, v in hy.items()}, "named_voiceprint": named_vp, **E}, open(EV + "/speaker_eval.json", "w"), indent=1)
print(json.dumps(E, indent=1, ensure_ascii=False))
