#!/usr/bin/env python
import json, sys, time
job = json.load(open(sys.argv[1])); out = sys.argv[2]; t0 = time.time()
import torch, numpy as np
from PIL import Image
from sentence_transformers import CrossEncoder
assert torch.cuda.device_count() == 1; name = torch.cuda.get_device_name(0); assert "5080" in name
m = CrossEncoder("/mnt/c/ai_models/llm/embedding/qwen3-vl-reranker-2b-1.0/bf16", device="cuda", model_kwargs={"torch_dtype": torch.bfloat16})
t_load = time.time() - t0; items = job["items"]; cache = {}
def doc(it):
    if "text" in it: return it["text"]
    p = it["image"]
    if p not in cache:
        im = Image.open(p).convert("RGB"); w, h = im.size; s = 768 / max(w, h)
        cache[p] = im.resize((int(w * s), int(h * s)), Image.LANCZOS) if s < 1 else im
    return {"image": cache[p]}
pairs = [(it["query"], doc(it)) for it in items]
order = sorted(range(len(pairs)), key=lambda i: -(len(pairs[i][1]) if isinstance(pairs[i][1], str) else 3000))
sc = np.zeros(len(pairs), dtype=np.float32); t1 = time.time(); bs = job["batch_size"]
for s in range(0, len(order), bs):
    idx = order[s:s + bs]
    sc[idx] = np.asarray(m.predict([pairs[i] for i in idx], prompt=job["instruction"], batch_size=bs, show_progress_bar=False), dtype=np.float32).reshape(-1)
torch.cuda.synchronize()
stats = {"n_pairs": len(pairs), "load_s": round(t_load, 2), "score_s": round(time.time() - t1, 2), "torch_max_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 1), "device": name}
np.save(out + ".npy", sc); json.dump({"pairs": [[it["qid"], it["doc"]] for it in items], "stats": stats}, open(out + ".json", "w")); print(json.dumps(stats))
