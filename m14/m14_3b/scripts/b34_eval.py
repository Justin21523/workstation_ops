#!/mnt/c/ai_tools/rag/venv/bin/python
import sys, json, re
sys.path.insert(0, "/mnt/c/ai_tools/rag/ai-inbox")
from common import *
from rag_query import run_queries
W = "/mnt/c/ai_projects/workstation_ops"; OUT = W + "/m14/m14_3b/evidence"
E2E = W + "/h3_3c2_final/previews/E2E3_6min_preview.mp4"; CLO = W + "/h3_3c_closure/previews/H3_3c_closure_preview.mp4"
gt = json.load(open(OUT + "/B3_e2e3_groundtruth_turns.json"))
pick = [gt[9], gt[len(gt) // 2], gt[-6]]
cases = [{"qid": "B3_starving", "q": "I am starving", "file": CLO, "gt": [2.9167, 5.5367], "note": "closure clip 2 turn 'About time, I am starving.' span 0.0-2.62 + clip offset 2.9167"}]
for i, g in enumerate(pick, 1):
    cases.append({"qid": f"B3_e2e3_{i}", "q": g["text"], "file": E2E, "gt": [g["start"], g["end"]], "note": f"E2E-3 clip {g['clip']} speaker {g['speaker']}"})
cases.append({"qid": "B4_harbor", "q": "harbor pier at dawn", "file": None, "gt": None, "note": "keyframe retrieval"})
res = {}
for rr in (False, True):
    r = run_queries([{"qid": c["qid"], "text": c["q"]} for c in cases], k=5, rerank=rr, topn=20, tag=f"ai_inbox_B34_rerank{int(rr)}", workdir=OUT + "/B34_query")
    res[rr] = {x["qid"]: x["hits"] for x in r["results"]}
rep = []
for c in cases:
    row = {"qid": c["qid"], "query": c["q"], "note": c["note"], "gt": c["gt"]}
    for rr in (False, True):
        hits = res[rr][c["qid"]]; row["rerank" if rr else "no_rerank"] = []
        found = None
        for rank, h in enumerate(hits, 1):
            ok = False
            if c["gt"]:
                ok = (h["file_path"] == c["file"] and h["media_type"] == "audio" and h["timestamp_start"] is not None
                      and h["timestamp_end"] >= c["gt"][0] - 1 and h["timestamp_start"] <= c["gt"][1] + 1)
            else:
                ok = h["domain"] == "h3_reference" and h["media_type"] == "video"
            row["rerank" if rr else "no_rerank"].append({"rank": rank, "domain": h["domain"], "media": h["media_type"], "file": h["file_path"].split("/")[-1], "ts": [h["timestamp_start"], h["timestamp_end"]], "speaker": h["speaker_id"], "match": ok, "text": h["text_head"][:70]})
            if ok and found is None: found = rank
        row["first_match_rank_" + ("rerank" if rr else "no_rerank")] = found
    rep.append(row)
json.dump(rep, open(OUT + "/B3_B4_results.json", "w"), indent=1, ensure_ascii=False)
for r in rep: print(r["qid"], "|", r["query"][:50], "| first match rank: no_rerank", r["first_match_rank_no_rerank"], "rerank", r["first_match_rank_rerank"], "| gt", r["gt"])
