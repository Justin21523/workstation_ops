#!/mnt/c/ai_tools/rag/venv/bin/python
"""M14-5 step 2C: write voiceprint names into h3_reference audio chunks (ONLY speaker_id and tags; vectors/ASR text untouched).
speaker_id := character name when margin >= roster margin_threshold (0.181) and span >= 0.5 s; tags += speaker_confidence:high (>=1.3 s) | speaker_confidence:short_segment (<1.3 s).
Otherwise speaker_id stays SPEAKER_xx.  Reversible: evidence/speaker_id_backup.json (chunk_id -> original SPEAKER_xx).  --undo restores."""
import sys, json, os, sqlite3, pyarrow as pa
sys.path.insert(0, "/mnt/c/ai_tools/rag/ai-inbox")
EV = "/mnt/c/ai_projects/workstation_ops/m14/m14_5/evidence"
import lancedb
t = lancedb.connect("/mnt/c/ai_projects/rag_store/lancedb").open_table("multimodal_chunks")
db = sqlite3.connect("/mnt/c/ai_tools/rag/ai-inbox/state/state.sqlite", timeout=60)
undo = "--undo" in sys.argv
bk = json.load(open(EV + "/speaker_id_backup.json")); vp = json.load(open(EV + "/speaker_embed_results.json"))["results"]
ids = list(bk)
rows = t.search().where("chunk_id IN (" + ",".join(f"'{i}'" for i in ids) + ")").limit(1000).to_arrow().to_pylist()
assert len(rows) == len(ids), (len(rows), len(ids))
n_named = 0
for r in rows:
    r.pop("_distance", None); r.pop("_rowid", None)
    tags = [x for x in (r["tags"] or []) if not x.startswith("speaker_confidence:")]
    if undo:
        r["speaker_id"] = bk[r["chunk_id"]]
    else:
        v = vp[r["chunk_id"]]
        if v["verdict"] == "confident":
            r["speaker_id"] = v["closest"]; tags.append("speaker_confidence:high" if v["seconds"] >= 1.3 else "speaker_confidence:short_segment"); n_named += 1
        else:
            r["speaker_id"] = bk[r["chunk_id"]]
    r["tags"] = tags
tbl = pa.Table.from_pylist(rows, schema=t.schema)
t.merge_insert("chunk_id").when_matched_update_all().execute(tbl)
for r in rows:
    db.execute("UPDATE chunks SET speaker=?, tags=? WHERE chunk_id=?", (r["speaker_id"], json.dumps(r["tags"]), r["chunk_id"]))
db.commit()
print("undo" if undo else "applied", "rows", len(rows), "named", n_named, "rows_in_table", t.count_rows())
