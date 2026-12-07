#!/usr/bin/env python3
"""Flat backup of H3-3a to ~/Downloads root with SOURCE_MAP + SHA256SUMS; never overwrites; verifies copies."""
import glob, hashlib, json, os, re, shutil, time
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; D = os.path.expanduser("~/Downloads"); OUT = "/mnt/c/ai_tools/comfyui/output"
P = f"h3_3a_{time.strftime('%Y%m%d_%H%M%S')}_"
files = {}
def add(path, name=None):
    files[name or os.path.relpath(path, H).replace("/", "__")] = path
for f in ["h3_3a_report.md", "claims_check.md", "h3_semantic_coverage_map.md", "result.json"]: add(f"{H}/{f}")
for pat in ["compiler_v3/*.py", "compiler_v3/tests/*", "scripts/*.py", "prompts_v3/*", "evidence/*.json", "evidence/*.jsonl", "evidence/*.log",
            "sheets/compare_*.jpg", "sheets/overview_*.jpg", "sheets/background_*.jpg", "sheets/V4_*.jpg"]:
    for f in glob.glob(f"{H}/{pat}"):
        if os.path.isfile(f) and os.path.getsize(f): add(f)
for f in glob.glob(f"{H}/evidence/prompts_v3_round1/*"): add(f)
for r in map(json.loads, open(f"{H}/evidence/results.jsonl")):
    if r.get("type") == "render" and r["set"] in ("V3", "V3r", "V3ctl"):
        add(f"{OUT}/{r['video']}", f"video_{r['set']}_{r['idx']}.mp4")
add("/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md", "CURRENT_STATE.md")
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
secret = re.compile(r"(sk-[A-Za-z0-9]{20}|hf_[A-Za-z0-9]{30}|ghp_[A-Za-z0-9]{30}|[MN][A-Za-z0-9_-]{23}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27}|\b\d{17,19}\b(?=.*discord))")
sums, smap = [], []
for name, src in sorted(files.items()):
    if "." not in name: name += ".txt"
    dst = f"{D}/{P}{name}"
    assert not os.path.exists(dst), dst
    if not src.endswith((".mp4", ".jpg")):
        assert not secret.search(open(src, errors="ignore").read()), f"possible secret: {src}"
    shutil.copy2(src, dst)
    h = sha(src); assert sha(dst) == h, dst
    sums.append(f"{h}  {P}{name}"); smap.append(f"{P}{name}\t{src}")
open(f"{D}/{P}SHA256SUMS.txt", "x").write("\n".join(sums) + "\n")
open(f"{D}/{P}SOURCE_MAP.tsv", "x").write("\n".join(smap) + "\n")
print(P, len(sums), "files verified")
