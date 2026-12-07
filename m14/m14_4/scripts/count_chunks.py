import lancedb, collections, sys, json
t=lancedb.connect("/mnt/c/ai_projects/rag_store/lancedb").open_table("multimodal_chunks")
r=t.to_arrow().select(["chunk_id","file_path","media_type","domain","timestamp_start","timestamp_end","tags"]).to_pylist()
ids=[x["chunk_id"] for x in r]
print("rows",len(r),"distinct",len(set(ids)))
print(collections.Counter((x["domain"],x["media_type"]) for x in r))
for x in sorted([x for x in r if x["media_type"]=="video"],key=lambda x:(x["file_path"],x["timestamp_start"])):
    print(" kf", x["file_path"].split("/")[-1], round(x["timestamp_start"],1), round(x["timestamp_end"],1))
