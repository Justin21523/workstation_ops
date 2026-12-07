#!/usr/bin/env python
"""Short-lived GPU worker (runs in /mnt/c/ai_tools/rag/venv). Loads Qwen3-VL-Embedding-2B, embeds one job file, writes
float32 [N,2048] npy + ids json + stats json, then EXITS (the parent never imports torch)."""
import json, sys, time, os, io
job = json.load(open(sys.argv[1])); out = sys.argv[2]
t0 = time.time()
import torch, numpy as np
from PIL import Image
from sentence_transformers import SentenceTransformer
MODEL = "/mnt/c/ai_models/llm/embedding/qwen3-vl-embedding-2b-1.0/bf16"
dev = "cuda"
assert torch.cuda.device_count() == 1, torch.cuda.device_count()
name = torch.cuda.get_device_name(0); assert "5080" in name, name
m = SentenceTransformer(MODEL, device=dev, model_kwargs={"torch_dtype": torch.bfloat16})
t_load = time.time() - t0
items = job["items"]; kind = job["kind"]; bs = job.get("batch_size", 8)
def prep(it):
    if "image" in it:
        im = Image.open(it["image"]).convert("RGB"); w, h = im.size; s = job.get("max_side", 896) / max(w, h)
        if s < 1: im = im.resize((int(w * s), int(h * s)), Image.LANCZOS)
        return im
    return it["text"][: job.get("max_chars", 3000)]
inputs = [prep(it) for it in items]
order = sorted(range(len(inputs)), key=lambda i: -(len(inputs[i]) if isinstance(inputs[i], str) else 4000))
vecs = np.zeros((len(inputs), 2048), dtype=np.float32)
t1 = time.time()
kw = {"prompt": job["prompt"]} if job.get("prompt") else {}
for s in range(0, len(order), bs):
    idx = order[s:s + bs]
    e = m.encode([inputs[i] for i in idx], batch_size=bs, convert_to_numpy=True, normalize_embeddings=False, **kw)
    vecs[idx] = e.astype(np.float32)
torch.cuda.synchronize()
stats = {"n": len(items), "kind": kind, "device": name, "load_s": round(t_load, 2), "encode_s": round(time.time() - t1, 2),
         "torch_max_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 1),
         "torch_max_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20, 1), "dtype": "bfloat16",
         "norms_min_max": [float(np.linalg.norm(vecs, axis=1).min()), float(np.linalg.norm(vecs, axis=1).max())], "dim": int(vecs.shape[1])}
np.save(out + ".npy", vecs); json.dump({"ids": [it["id"] for it in items], "stats": stats}, open(out + ".json", "w"))
print(json.dumps(stats))
