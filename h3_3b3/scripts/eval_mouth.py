#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""Section 4 validation against Justin's labels on H3-3b2 Clips. Ground truth: only D2_94001 clip 2 has the wrong mouth."""
import json, importlib.util, importlib.machinery, collections, sys
P, W = "/mnt/c/ai_projects/workstation_ops/h3_3b2", "/mnt/c/ai_projects/workstation_ops/h3_3b3"
loader = importlib.machinery.SourceFileLoader("spk", "/mnt/c/ai_tools/agent/h3-speaker-qc")
spk = importlib.util.module_from_spec(importlib.util.spec_from_loader("spk", loader)); loader.exec_module(spk)
pictures = spk.pictures_of("06e7950c-0690-4853-9da3-74474b101ff0")
only = sys.argv[1:]
out = {}
for line in open(P + "/evidence/renders.jsonl"):
    r = json.loads(line)
    name = f"{r['label']}_try{r['rerolls']}"
    if not r["lines"] or (only and not any(name.startswith(o) for o in only)):
        continue
    turns = [{"speaker_key": k, "start": t["span"][0], "end": t["span"][1]} for (k, _), t in zip(r["lines"], r["final"]["turns"]) if t.get("span")]
    res = spk.analyse(f"{P}/videos/{name}.mp4", turns, pictures)
    if r["label"] == "D2_94001_2":
        truth = "wrong"
    elif r["group"] in ("D1", "D2", "D3", "D4", "D7") or r["label"] in ("D5_original_94001", "D5_original_94002", "D5_profile_94002"):
        truth = "correct"
    else:
        truth = "unlabeled"
    out[name] = {"truth": truth, **res}
    print(name, truth, res["mouth_verdict"], [(t["expected"], t["verdict"][:4], t["own"], t["others"], [(f["character"], f["x"]) for f in t["faces"]]) for t in res["turns"]], flush=True)
table = collections.Counter((v["truth"], v["mouth_verdict"]) for v in out.values())
print({f"{a}->{b}": n for (a, b), n in sorted(table.items())})
if not only:
    json.dump({"clips": out, "confusion": {f"{a}->{b}": n for (a, b), n in table.items()}}, open(W + "/evidence/mouth_eval.json", "w"), indent=1)
