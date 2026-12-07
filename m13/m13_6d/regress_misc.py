#!/usr/bin/python3
"""M13-6d: ltx-preview x2 + img-gen x4 on the live ComfyUI. usage: regress_misc.py <label>   -> evidence/regress_<label>/misc/summary.json"""
import json, os, subprocess, sys, time
label = sys.argv[1]
D = f"/mnt/c/ai_projects/workstation_ops/m13/m13_6d/evidence/regress_{label}/misc"; os.makedirs(D, exist_ok=True)
P = "a red fox standing in a snowy forest at dawn, soft light, detailed fur"
jobs = [("ltx_1280x704", ["ltx-preview", "--prompt", "a paper boat floating down a small stream, gentle camera pan", "--sec", "2", "--size", "1280x704", "--seed", "4242", "--out", D, "--name", "ltx1280"]),
        ("ltx_1024x576", ["ltx-preview", "--prompt", "a paper boat floating down a small stream, gentle camera pan", "--sec", "2", "--size", "1024x576", "--seed", "4242", "--out", D, "--name", "ltx1024"]),
        ("img_flux", ["img-gen", "--engine", "flux", "--prompt", P, "--seed", "4242", "--out", D, "--name", "flux"]),
        ("img_qwen", ["img-gen", "--engine", "qwen", "--prompt", P, "--seed", "4242", "--out", D, "--name", "qwen"]),
        ("img_qwen_turbo", ["img-gen", "--engine", "qwen-turbo", "--prompt", P, "--seed", "4242", "--out", D, "--name", "qwenturbo"]),
        ("img_qwen_transparent", ["img-gen", "--engine", "qwen-turbo", "--transparent", "--prompt", "a single wooden treasure chest, isolated prop", "--seed", "4242", "--out", D, "--name", "transp"])]
res = {}
for name, cmd in jobs:
    t0 = time.time(); r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    meta = {}
    for f in sorted(os.listdir(D)):
        if f.endswith(".json") and f.split("_")[0].startswith(cmd[-1][:5]) and f != "summary.json":
            meta = json.load(open(f"{D}/{f}"))
    res[name] = {"rc": r.returncode, "sec": round(time.time() - t0, 1), "tail": r.stdout.strip().splitlines()[-1:] if r.stdout else r.stderr[-200:], "meta": {k: meta.get(k) for k in ("black_frames", "vram_peak_mib", "memavail_min_gib", "alpha", "alpha_stats", "size", "seed")}}
    print(name, res[name]["rc"], res[name]["sec"], flush=True)
res["all_ok"] = all(v["rc"] == 0 for v in res.values())
json.dump(res, open(f"{D}/summary.json", "w"), indent=1, ensure_ascii=False, default=str); print("all_ok", res["all_ok"])
