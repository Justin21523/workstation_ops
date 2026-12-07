#!/mnt/c/ai_tools/rag/venv/bin/python
"""0a: rebuild multimodal_chunks with the M14 column set from state.sqlite + raw2048 cold backup (NO GPU). Old table is kept as multimodal_chunks__old_m14_3b."""
import sys, os, json, shutil, numpy as np, time
sys.path.insert(0, "/mnt/c/ai_tools/rag/ai-inbox")
from common import *
import ai_inbox as ib, lancedb
OUT = "/mnt/c/ai_projects/workstation_ops/m14/m14_3b/evidence"
db = lancedb.connect(LANCE_DIR); old = db.open_table(TABLE)
oldrows = {r["chunk_id"]: r for r in old.to_arrow().to_pylist()}
st = open_state(readonly=True)
vecs = {}
for ck in st.execute("SELECT shard FROM checkpoints"):
    ids = json.load(open(ck["shard"].replace(".npy", ".ids.json")))["ids"]; v = np.load(ck["shard"])
    for i, c in enumerate(ids): vecs[c] = v[i]
rows = []
for r in st.execute("SELECT c.*, f.domain, f.truth_scope FROM chunks c JOIN files f ON f.path=c.path WHERE c.status='indexed'"):
    v = vecs[r["chunk_id"]][:DIM].astype(np.float32); v /= np.linalg.norm(v); o = oldrows[r["chunk_id"]]
    rows.append({"chunk_id": r["chunk_id"], "source_sha256": r["sha256"], "domain": r["domain"], "truth_scope": r["truth_scope"], "media_type": r["media_type"],
                 "file_path": r["path"], "title": r["title"] or "", "page": r["page"] or 0, "chunk_index": r["idx"],
                 "caption_or_text": r["text"] if r["media_type"] != "image" else "", "tags": [], "timestamp_start": None, "timestamp_end": None, "speaker_id": None,
                 "extractor_version": EXTRACTOR_IMAGE if r["media_type"] == "image" else EXTRACTOR_TEXT, "batch_id": o["batch_id"], "created_at": o["created_at"], "vector": v.astype(np.float16)})
tmp = db.create_table("multimodal_chunks_new", schema=ib.lance_schema()); tmp.add(rows)
new = db.open_table("multimodal_chunks_new").to_arrow().to_pylist(); nm = {r["chunk_id"]: r for r in new}
rep = {"old_rows": len(oldrows), "new_rows": len(new), "same_chunk_id_set": set(oldrows) == set(nm),
       "vectors_identical": all(np.array_equal(np.asarray(oldrows[c]["vector"], dtype=np.float16), np.asarray(nm[c]["vector"], dtype=np.float16)) for c in nm),
       "text_identical": all(oldrows[c]["caption_or_text"] == nm[c]["caption_or_text"] and oldrows[c]["file_path"] == nm[c]["file_path"] and oldrows[c]["file_sha256"] == nm[c]["source_sha256"] for c in nm)}
print(json.dumps(rep))
if not (rep["old_rows"] == rep["new_rows"] and rep["same_chunk_id_set"] and rep["vectors_identical"] and rep["text_identical"]):
    db.drop_table("multimodal_chunks_new"); json.dump(rep, open(OUT + "/0a_rebuild_FAILED.json", "w")); sys.exit("STOP: rebuild mismatch; old table untouched")
del db, old, tmp
os.rename(LANCE_DIR + "/multimodal_chunks.lance", LANCE_DIR + "/multimodal_chunks__old_m14_3b.lance")
os.rename(LANCE_DIR + "/multimodal_chunks_new.lance", LANCE_DIR + "/multimodal_chunks.lance")
ib.build_fts()
t = lancedb.connect(LANCE_DIR).open_table(TABLE)
rep["final_rows"] = t.count_rows(); rep["columns"] = [f.name for f in t.schema]; rep["vector_type"] = str(t.schema.field("vector").type)
json.dump(rep, open(OUT + "/0a_rebuild_report.json", "w"), indent=1); print(json.dumps(rep, indent=1))
