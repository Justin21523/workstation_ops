#!/usr/bin/env python
"""M14-1 benchmark. Runs in /mnt/c/ai_tools/rag/venv but NEVER imports torch (embeddings come from raw/emb_*.npy).
usage: bench.py stage1 | rerank_prep | stage3"""
import json, os, re, shutil, sys, time, statistics, hashlib, traceback
import numpy as np, pyarrow as pa, lancedb
from lancedb.index import IvfPq, IvfSq
BASE = "/mnt/c/ai_projects/workstation_ops/m14/m14_1"; RAW = BASE + "/raw"
STORE = "/mnt/c/ai_projects/rag_store/lancedb_m14_1_test"
C = json.load(open(RAW + "/corpus_final.json")); G = json.load(open(BASE + "/queries_gold.json"))
assert hashlib.sha256(open(BASE + "/queries_gold.json", "rb").read()).hexdigest() == open(BASE + "/queries_gold.sha256").read().split()[0], "queries_gold.json changed!"
Q = G["queries"]; qids = [q["qid"] for q in Q]
txt_ids = [c["id"] for c in C["chunks"]]; img_ids = [i["id"] for i in C["images"]]; doc_ids = txt_ids + img_ids
DOC = np.vstack([np.load(RAW + "/emb_docs_text.npy"), np.load(RAW + "/emb_docs_img.npy")]); QV = np.load(RAW + "/emb_queries.npy")
assert json.load(open(RAW + "/emb_docs_text.json"))["ids"] == txt_ids and json.load(open(RAW + "/emb_docs_img.json"))["ids"] == img_ids
assert json.load(open(RAW + "/emb_queries.json"))["ids"] == qids
DIMS = [2048, 1024, 512, 256]; DTYPES = ["float32", "float16", "int8"]
def crop(x, d):
    y = x[:, :d].astype(np.float32); return y / np.linalg.norm(y, axis=1, keepdims=True)
def quant_int8(x):
    s = np.abs(x).max(axis=1, keepdims=True); return np.round(x / s * 127).astype(np.int8), (s / 127).astype(np.float32)
def dequant(q, s): return q.astype(np.float32) * s
def metrics(ranked):  # ranked: dict qid -> list of doc ids
    h5 = h10 = mrr = 0.0; per = {}
    for q in Q:
        gold = set(q["gold_any"]); r = ranked[q["qid"]][:10]
        pos = next((i + 1 for i, d in enumerate(r) if d in gold), None)
        a5 = 1.0 if pos and pos <= 5 else 0.0; a10 = 1.0 if pos else 0.0; m = 1.0 / pos if pos else 0.0
        h5 += a5; h10 += a10; mrr += m; t = per.setdefault(q["type"], [0, 0, 0, 0]); t[0] += a5; t[1] += a10; t[2] += m; t[3] += 1
    n = len(Q); return {"hit@5": round(h5 / n, 4), "hit@10": round(h10 / n, 4), "mrr": round(mrr / n, 4),
                        "by_type": {k: {"hit@5": round(v[0] / v[3], 3), "hit@10": round(v[1] / v[3], 3), "mrr": round(v[2] / v[3], 3), "n": v[3]} for k, v in per.items()}}
def dirsize(p): return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs)
def pct(xs, p): xs = sorted(xs); return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 3)
def tok(s):
    s = s.lower(); out = re.findall(r"[a-z0-9_]+", s)
    for run in re.findall(r"[一-鿿]+", s):
        out += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
    return " ".join(out)
def rrf(lists, k=60, top=50):
    sc = {}
    for lst in lists:
        for r, d in enumerate(lst[:top]): sc[d] = sc.get(d, 0) + 1 / (k + r + 1)
    return [d for d, _ in sorted(sc.items(), key=lambda x: -x[1])]
def make_table(db, name, d, dtype):
    v = crop(DOC, d)
    if dtype == "float32": col = pa.array(list(v), pa.list_(pa.float32(), d)); t = pa.table({"id": doc_ids, "vector": col})
    elif dtype == "float16": col = pa.array(list(v.astype(np.float16)), pa.list_(pa.float16(), d)); t = pa.table({"id": doc_ids, "vector": col})
    else:
        q, s = quant_int8(v); col = pa.array(list(q), pa.list_(pa.int8(), d)); t = pa.table({"id": doc_ids, "vector": col, "scale": s[:, 0]})
    return db.create_table(name, t, mode="overwrite")
def qvec(d, dtype):
    q = crop(QV, d)
    return q if dtype == "float32" else q.astype(np.float16) if dtype == "float16" else q
def lance_search(tbl, qv, dtype, k=50):
    return tbl.search(qv, vector_column_name="vector").metric("cosine").limit(k).to_list()
def run_config(db, d, dtype, index):
    name = f"t_{d}_{dtype}_{index}"; rec = {"dim": d, "dtype": dtype, "index": index, "table": name}
    tbl = make_table(db, name, d, dtype); rec["rows"] = tbl.count_rows()
    if index != "flat":
        t0 = time.time()
        try:
            if index == "ivf_pq": tbl.create_index("vector", config=IvfPq(distance_type="cosine", num_partitions=2, num_sub_vectors=max(1, d // 8), num_bits=8, sample_rate=256))
            else: tbl.create_index("vector", config=IvfSq(distance_type="cosine", num_partitions=2))
            rec.update(index_build_ok=True, index_build_s=round(time.time() - t0, 3), index_error=None)
        except Exception as e:
            rec.update(index_build_ok=False, index_build_s=round(time.time() - t0, 3), index_error=f"{type(e).__name__}: {str(e)[:300]}")
    else: rec.update(index_build_ok=None, index_build_s=0.0, index_error=None)
    rec["disk_bytes"] = dirsize(STORE + f"/{name}.lance"); rec["bytes_per_row"] = round(rec["disk_bytes"] / rec["rows"], 1)
    # query via LanceDB
    lat = []; ranked = {}; rec["query_ok"] = True; rec["query_error"] = None; rec["eval_method"] = "lancedb"
    try:
        for qi, q in enumerate(Q):
            qv = qvec(d, dtype)[qi]
            res = lance_search(tbl, qv, dtype)  # first call (warm-up, also surfaces errors)
            ranked[q["qid"]] = [r["id"] for r in res]
            for _ in range(5):
                t0 = time.perf_counter(); lance_search(tbl, qv, dtype, 10); lat.append((time.perf_counter() - t0) * 1000)
    except Exception as e:
        rec["query_ok"] = False; rec["query_error"] = f"{type(e).__name__}: {str(e)[:400]}"
        # int8: also try an int8 query vector, then fall back to numpy dequant eval (labelled)
        if dtype == "int8":
            try:
                qq, _ = quant_int8(crop(QV, d)); tbl.search(qq[0], vector_column_name="vector").metric("cosine").limit(5).to_list(); rec["query_error_int8_query"] = None
            except Exception as e2: rec["query_error_int8_query"] = f"{type(e2).__name__}: {str(e2)[:300]}"
            v = crop(DOC, d); qd, s = quant_int8(v); dq = dequant(qd, s); qn = crop(QV, d)
            ranked = {q["qid"]: [doc_ids[j] for j in np.argsort(-(dq @ qn[qi]))[:50]] for qi, q in enumerate(Q)}
            rec["eval_method"] = "numpy_dequant (LanceDB query unsupported)"; lat = []
    rec["latency_ms_p50"] = pct(lat, 50) if lat else None; rec["latency_ms_p95"] = pct(lat, 95) if lat else None
    rec["vector_only"] = metrics(ranked); rec["_ranked"] = {k: v[:50] for k, v in ranked.items()}
    return rec
def stage1():
    shutil.rmtree(STORE, ignore_errors=True); os.makedirs(STORE); db = lancedb.connect(STORE)
    # --- FTS (Tantivy) over text chunks only
    from lancedb.index import FTS
    t = pa.table({"id": txt_ids, "text_tok": [tok(c["text"]) for c in C["chunks"]]}); ft = db.create_table("fts", t, mode="overwrite")
    t0 = time.time(); ft.create_index("text_tok", config=FTS(base_tokenizer="whitespace", lower_case=True, remove_stop_words=False, stem=False), replace=True); fts_build = round(time.time() - t0, 3)
    bm = {}; blat = []
    for q in Q:
        qt = tok(q["query"])
        t0 = time.perf_counter()
        try: r = ft.search(qt, query_type="fts").limit(50).to_list(); bm[q["qid"]] = [x["id"] for x in r]
        except Exception as e: bm[q["qid"]] = []; print("fts err", q["qid"], str(e)[:120])
        blat.append((time.perf_counter() - t0) * 1000)
    # standalone tantivy-py BM25 for comparison (LanceDB 0.42 removed its Tantivy integration)
    import tantivy
    sb = tantivy.SchemaBuilder(); sb.add_text_field("id", stored=True, tokenizer_name="raw"); sb.add_text_field("body", stored=False, tokenizer_name="default"); sch = sb.build()
    tdir = BASE + "/raw/tantivy_idx"; shutil.rmtree(tdir, ignore_errors=True); os.makedirs(tdir)
    t0 = time.time(); ix = tantivy.Index(sch, path=tdir); w = ix.writer(50_000_000, 1)
    for c in C["chunks"]: w.add_document(tantivy.Document(id=c["id"], body=tok(c["text"])))
    w.commit(); ix.reload(); tv_build = round(time.time() - t0, 3); tv = {}; tlat = []
    for q in Q:
        t0 = time.perf_counter()
        try:
            qq = ix.parse_query(tok(q["query"]), ["body"]); hits = ix.searcher().search(qq, 50).hits
            tv[q["qid"]] = [ix.searcher().doc(a)["id"][0] for sc, a in hits]
        except Exception as e: tv[q["qid"]] = []; print("tantivy err", q["qid"], str(e)[:120])
        tlat.append((time.perf_counter() - t0) * 1000)
    import importlib.metadata as md
    fts = {"engine_used_for_hybrid": "LanceDB native FTS (BM25); Tantivy integration removed in lancedb 0.42.1",
           "native": {"build_s": fts_build, "latency_ms_p50": pct(blat, 50), "latency_ms_p95": pct(blat, 95), "disk_bytes": dirsize(STORE + "/fts.lance"), "bm25_only": metrics(bm)},
           "tantivy_py_standalone": {"version": md.version("tantivy"), "build_s": tv_build, "latency_ms_p50": pct(tlat, 50), "latency_ms_p95": pct(tlat, 95), "disk_bytes": dirsize(tdir), "bm25_only": metrics(tv)},
           "tokenizer": "latin words + overlapping CJK bigrams (pre-tokenized)"}
    # --- vector matrix
    cfgs = [(d, dt, "flat") for d in DIMS for dt in DTYPES] + [(d, dt, "ivf_pq") for d in DIMS for dt in DTYPES] + [(512, dt, "ivf_sq") for dt in DTYPES]
    results = []
    for d, dt, ix in cfgs:
        r = run_config(db, d, dt, ix); 
        hy = {q: rrf([r["_ranked"][q], bm.get(q, [])]) for q in qids}
        r["hybrid_rrf"] = metrics(hy); r["_hybrid"] = {k: v[:20] for k, v in hy.items()}
        recall20 = sum(1 for q in Q if set(q["gold_any"]) & set(hy[q["qid"]][:20])) / len(Q); r["hybrid_recall@20"] = round(recall20, 4)
        results.append(r); print(f'{d:5d} {dt:8s} {ix:7s} idx_ok={r["index_build_ok"]} q_ok={r["query_ok"]} disk={r["disk_bytes"]/1024:.0f}KB h@5={r["vector_only"]["hit@5"]} hyb@5={r["hybrid_rrf"]["hit@5"]} p50={r["latency_ms_p50"]}', flush=True)
    import importlib.metadata as md
    out = {"lancedb": lancedb.__version__, "pyarrow": pa.__version__, "tantivy": md.version("tantivy"), "queries_gold_sha256": open(BASE + "/queries_gold.sha256").read().split()[0],
           "n_docs": len(doc_ids), "n_text": len(txt_ids), "n_img": len(img_ids), "n_queries": len(Q), "fts": fts, "bm25_ranked": bm, "configs": results}
    json.dump(out, open(RAW + "/stage1_results.json", "w"), ensure_ascii=False)
def rerank_prep():
    R = json.load(open(RAW + "/stage1_results.json")); pairs = {}
    for c in R["configs"]:
        for qid, lst in c["_hybrid"].items():
            for d in lst[:20]: pairs[(qid, d)] = 1
    items = []; text = {c["id"]: c["text"] for c in C["chunks"]}; imgp = {i["id"]: i["path"] for i in C["images"]}; qt = {q["qid"]: q["query"] for q in Q}
    for (qid, d) in sorted(pairs):
        items.append({"qid": qid, "doc": d, "query": qt[qid], **({"text": text[d][:2500]} if d in text else {"image": imgp[d]})})
    json.dump({"items": items, "instruction": "Retrieve images or text relevant to the user's query.", "batch_size": 4}, open(RAW + "/job_rerank.json", "w"), ensure_ascii=False)
    print("unique pairs:", len(items), "of max", sum(len(c["_hybrid"]) for c in R["configs"]) * 20)
def stage3():
    R = json.load(open(RAW + "/stage1_results.json")); S = np.load(RAW + "/rerank_scores.npy"); ids = json.load(open(RAW + "/rerank_scores.json"))["pairs"]
    sc = {(a, b): float(s) for (a, b), s in zip(ids, S)}
    for c in R["configs"]:
        rr = {q: sorted(lst[:20], key=lambda d: -sc[(q, d)])[:10] for q, lst in c["_hybrid"].items()}
        c["hybrid_rerank20"] = metrics(rr)
    json.dump(R, open(RAW + "/stage3_results.json", "w"), ensure_ascii=False)
    print("done")
if __name__ == "__main__": {"stage1": stage1, "rerank_prep": rerank_prep, "stage3": stage3}[sys.argv[1]]()
