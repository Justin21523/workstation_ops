#!/usr/bin/env python3
"""Flat, never-overwriting backup to ~/Downloads with SOURCE_MAP + SHA256SUMS (verified). No weights, tokens or reference audio."""
import glob, hashlib, json, os, shutil, time
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
D = os.path.expanduser("~/Downloads"); P = f"h3_2b_{time.strftime('%Y%m%d_%H%M%S')}"
src = {}
add = lambda path, name: src.__setitem__(f"{P}_{name}", path)
for f in ("h3_2b_report.md", "result.json", "results.jsonl", "seeds.json"): add(f"{H}/{f}", f)
for f in glob.glob(f"{H}/scripts/*"):
    if os.path.isfile(f) and f.endswith((".py", ".sh")): add(f, "script_" + os.path.basename(f))
for f in glob.glob(f"{H}/evidence/*"):
    if f.endswith((".json", ".jsonl", ".log", ".txt")): add(f, "evidence_" + os.path.basename(f))
for f in glob.glob(f"{H}/sheets/*.jpg"): add(f, os.path.basename(f))
add("/mnt/c/ai_tools/agent/h3-dialogue-qc", "tool_h3-dialogue-qc.py")
add("/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md", "CURRENT_STATE.md")
rows = [json.loads(l) for l in open(f"{H}/results.jsonl")] + [json.loads(l) for l in open(f"{H}/../h3_2/results.jsonl" if os.path.exists(f"{H}/../h3_2/results.jsonl") else f"{H}/../h3_2/evidence/results.jsonl")]
for r in rows:
    if r.get("type") != "render" or not r.get("video") or r.get("void"): continue
    two = r["set"] == "S3"
    pair = r["set"] == "hold8" and r["cond"] in ("C0", "C7") and r["idx"] <= 4
    if two or pair: add("/mnt/c/ai_tools/comfyui/output/" + r["video"], f"{'S3' if two else 'compare'}_{r['cond']}_s{r['idx']}.mp4")
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
for name, path in sorted(src.items()):
    with open(path, "rb") as a, open(f"{D}/{name}", "xb") as b: shutil.copyfileobj(a, b)
open(f"{D}/{P}_SOURCE_MAP.txt", "x").write("".join(f"{n}\t{p}\n" for n, p in sorted(src.items())))
names = sorted(src) + [f"{P}_SOURCE_MAP.txt"]
open(f"{D}/{P}_SHA256SUMS.txt", "x").write("".join(f"{sha(f'{D}/{n}')}  {n}\n" for n in names))
bad = sum(sha(f"{D}/{n}") != h for h, n in (l.split() for l in open(f"{D}/{P}_SHA256SUMS.txt"))) + sum(sha(src[n]) != sha(f"{D}/{n}") for n in src)
print(P, "files", len(names) + 1, "bad", bad, "MB", sum(os.path.getsize(f"{D}/{n}") for n in names) // 10**6)
