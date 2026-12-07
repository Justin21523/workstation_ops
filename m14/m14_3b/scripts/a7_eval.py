#!/mnt/c/ai_tools/rag/venv/bin/python
"""A7: M14-1 queries_gold.json on the NEW production table. Gold chunk ids (cNNNN) are mapped to new chunks by file + text-prefix;
image golds by sha256. Reports text subset (text + zh_to_en, md already ingested) and all 50, with and without rerank."""
import json, sys, re, hashlib, os, collections
sys.path.insert(0, "/mnt/c/ai_tools/rag/ai-inbox")
from common import *
from rag_query import run_queries
M1 = "/mnt/c/ai_projects/workstation_ops/m14/m14_1"; OUT = os.environ.get("A7_OUT", "/mnt/c/ai_projects/workstation_ops/m14/m14_3/evidence")
G = json.load(open(M1 + "/queries_gold.json"))["queries"]; C = json.load(open(M1 + "/raw/corpus_final.json"))
gch = {c["id"]: c for c in C["chunks"]}; gimg = {i["id"]: i["path"] for i in C["images"]}
norm = lambda s: re.sub(r"\s+", "", s)
db = open_state(readonly=True)
chunks = db.execute("SELECT chunk_id, path, title, text FROM chunks WHERE media_type!='image'").fetchall()
by_file = collections.defaultdict(list)
for r in chunks: by_file[r["path"]].append((r["chunk_id"], norm(r["text"])))
sha2paths = collections.defaultdict(set)
for r in db.execute("SELECT path, sha256 FROM files WHERE media_type='image'"): sha2paths[r["sha256"]].add(r["path"])
def new_ids_for_text(cid):
    c = gch[cid]; pre = norm(c["text"])[:60]; hits = set()
    for path, lst in by_file.items():
        if path.endswith("/" + c["file"]) or path.endswith(c["file"]):
            hits |= {i for i, t in lst if pre in t}
    return hits
img_ids = {}
for iid, p in gimg.items():
    s = sha256_file(p) if os.path.exists(p) else None
    img_ids[iid] = {r["chunk_id"] for r in db.execute("SELECT chunk_id FROM chunks WHERE sha256=?", (s,))} if s else set()
gold_new, unmapped = {}, []
for q in G:
    ids = set()
    for g in q["gold_any"]:
        ids |= (new_ids_for_text(g) if g in gch else img_ids.get(g, set()))
    gold_new[q["qid"]] = ids
    if not ids: unmapped.append((q["qid"], q["type"]))
json.dump({"unmapped": unmapped, "mapped": {k: sorted(v) for k, v in gold_new.items()}}, open(OUT + "/A7_gold_mapping.json", "w"), indent=1)
print("unmapped gold (no equivalent chunk in the new store):", unmapped)
def metrics(res, qs):
    h5 = h10 = mrr = 0
    for q in qs:
        ranked = [h["chunk_id"] for h in res[q["qid"]]]; g = gold_new[q["qid"]]
        r = next((i + 1 for i, c in enumerate(ranked) if c in g), None)
        h5 += bool(r and r <= 5); h10 += bool(r and r <= 10); mrr += (1 / r) if r else 0
    n = len(qs); return {"n": n, "hit@5": round(h5 / n, 4), "hit@10": round(h10 / n, 4), "mrr@10": round(mrr / n, 4)}
queries = [{"qid": q["qid"], "text": q["query"]} for q in G]
out = {}
for rr in (False, True):
    r = run_queries(queries, k=10, rerank=rr, topn=20, tag=f"ai_inbox_A7_rerank{int(rr)}", workdir=OUT + "/A7_query")
    res = {x["qid"]: x["hits"] for x in r["results"]}
    json.dump(r, open(OUT + f"/A7_results_rerank{int(rr)}.json", "w"), ensure_ascii=False)
    text_sub = [q for q in G if q["type"] in ("text", "zh_to_en") and gold_new[q["qid"]]]
    img_sub = [q for q in G if q["type"] == "image"]
    out["rerank" if rr else "no_rerank"] = {"text_subset": metrics(res, text_sub), "text_only_28": metrics(res, [q for q in text_sub if q["type"] == "text"]),
        "zh_to_en_10": metrics(res, [q for q in text_sub if q["type"] == "zh_to_en"]), "all_50": metrics(res, G),
        "image_12_mapped_only": metrics(res, [q for q in img_sub if gold_new[q["qid"]]]) if any(gold_new[q["qid"]] for q in img_sub) else None,
        "stats": r["stats"], "misses_text_subset": [q["qid"] for q in text_sub if not any(h["chunk_id"] in gold_new[q["qid"]] for h in res[q["qid"]][:5])]}
    print(json.dumps(out["rerank" if rr else "no_rerank"], ensure_ascii=False), flush=True)
json.dump(out, open(OUT + "/A7_metrics.json", "w"), ensure_ascii=False, indent=1)
