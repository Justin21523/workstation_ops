#!/usr/bin/env python3
"""Per (set, cond) table; same-seed flips for s8 are against the H3-2 C0 baseline (same prompt base, same seeds)."""
import json, collections
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
load = lambda p: [r for r in map(json.loads, open(p)) if r.get("type") == "render" and "verdict" in r and not r.get("void")]
rows = load(f"{H}/evidence/results.jsonl")
base = {(r["seed"]): r for r in load(f"{H}/../h3_2/evidence/results.jsonl") if r["cond"] == "C0" and r["set"] == "s8"}
g = collections.defaultdict(list)
for r in rows: g[(r["set"], r["cond"])].append(r)
out = {}
for (s, c), rs in sorted(g.items()):
    ref = base if s == "s8" else {r["seed"]: r for r in g.get((s, "C0"), [])}
    d = {k: sum(r["verdict"] == k for r in rs) for k in ("PASS", "WARN", "FAIL")}
    d.update(n=len(rs), garble=sum(r["extra_chars"] > 8 for r in rs), mean_extra=round(sum(r["extra_chars"] for r in rs) / len(rs), 1),
             fail_to_pass=sum(r["verdict"] == "PASS" and ref.get(r["seed"], {}).get("verdict") == "FAIL" for r in rs) if c != "C0" else None,
             pass_to_fail=sum(r["verdict"] == "FAIL" and ref.get(r["seed"], {}).get("verdict") == "PASS" for r in rs) if c != "C0" else None,
             wall_median=sorted(r["wall_s"] for r in rs)[len(rs) // 2])
    out[f"{s}/{c}"] = d
    print(f"{s}/{c}", d)
    for r in sorted(rs, key=lambda r: r["idx"]): print("     ", r["idx"], r["verdict"], r["cer"], r["extra_chars"], r["asr"][:150])
