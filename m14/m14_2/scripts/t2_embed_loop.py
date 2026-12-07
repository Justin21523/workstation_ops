#!/usr/bin/env python
"""T2 BATCH payload: the M14-1 embedding model encoding the 312 doc chunks over and over (up to MAX_S) so the lease is busy on the 5080."""
import json, sys, time, os
import torch
from sentence_transformers import SentenceTransformer
K = "/mnt/c/ai_projects/workstation_ops/m14/m14_1"
items = json.load(open(K + "/raw/job_docs_text.json"))["items"]
texts = [i["text"][:3000] for i in items]
m = SentenceTransformer("/mnt/c/ai_models/llm/embedding/qwen3-vl-embedding-2b-1.0/bf16", device="cuda", model_kwargs={"torch_dtype": torch.bfloat16})
t0 = time.time(); n = 0
while time.time() - t0 < float(sys.argv[1]):
    m.encode(texts, batch_size=8, convert_to_numpy=True); n += 1
    print(f"PASS {n} t={time.time()-t0:.1f}s vram_alloc={torch.cuda.max_memory_allocated()/2**20:.0f}MiB", flush=True)
print("finished without preemption", flush=True)
