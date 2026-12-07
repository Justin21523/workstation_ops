#!/usr/bin/env python3
"""M40B step 1: roll refscan2_files.tsv up into retire units and write cleanup_plan.tsv (read-only).

Unit = maximal directory at depth >= 3 under /mnt/c/ai_models (never a ComfyUI root / category dir / protected /
read-only frozen dir) whose weight files (>= 10 MiB) are all non-STRONG; weight files directly inside a container
dir are file units.  Freed bytes = sum of sizes of sha256 whose EVERY path (scan_cache) lies inside the unit set
(nlink-safe: shared inodes with live paths are not counted).
"""
import collections, csv, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refscan as rs

R = rs.R
OUT = os.path.dirname(os.path.abspath(__file__))
SUPERSEDED = [  # replaced by the M4 selection, retire only after 4-A acceptance
    (re.compile(r"ltx-2\.3-22b-dev(?!.*distilled)|ltx-2\.3-22b-dev[-_.]", re.I), "ltx-2.3 dev"),
    (re.compile(r"flux\.?2[-_]?dev|FLUX\.2-dev", re.I), "FLUX.2 dev"),
    (re.compile(r"ltxv-[0-9.]+b-0\.9|LTX-Video|ltxv-13b|ltxv-2b", re.I), "ltxv 0.9.x"),
    (re.compile(r"(^|/)svd[_-]|stable-video-diffusion", re.I), "svd"),
    (re.compile(r"v1-5-pruned|stable-diffusion-v1-5|sd15|sd1\.5", re.I), "sd1.5"),
]
NAMED = [(re.compile(r"Qwen3\.8-Flash-Next/GSQ-RCO/IQ3_XXS"), "Owner 點名退役：Qwen3.8-Flash-Next GSQ-RCO IQ3_XXS")]


def main():
    rows = list(csv.DictReader(open(f"{OUT}/refscan2_files.tsv"), delimiter="\t"))
    cache = json.load(open(f"{R}/_manifest/scan_cache.json"))
    prot = [l.strip() for l in open(f"{R}/_manifest/protected.txt") if l.strip() and not l.startswith("#")]
    roots = rs.comfy_roots()
    grade = {r["path"]: r for r in rows}
    # every file of the tree (incl. < 10 MiB) per dir
    by_dir = collections.defaultdict(list)
    for p in cache:
        d = os.path.dirname(p)
        while d.startswith(R + "/"):
            by_dir[d].append(p)
            d = os.path.dirname(d)

    def depth(d):
        return len(d[len(R) + 1:].split("/")) if d != R else 0

    def blocked(d):
        return (d in roots or depth(d) < 3 or any(d == q or d.startswith(q + "/") or q.startswith(d + "/") for q in prot)
                or not os.access(d, os.W_OK))

    def dir_ok(d):  # all weight files inside are non-strong
        ws = [p for p in by_dir[d] if p in grade]
        return ws and all(grade[p]["ref"] != "strong" for p in ws)

    units = {}
    named_hits = set()
    for p, r in grade.items():
        is_named = any(rx.search(p) for rx, _ in NAMED)
        if r["ref"] == "strong" and not is_named:
            continue
        d = os.path.dirname(p)
        best = None
        while d.startswith(R + "/") and not blocked(d) and (dir_ok(d) or (is_named and any(rx.search(d) for rx, _ in NAMED))):
            best = d
            d = os.path.dirname(d)
        units[best or p] = True
        if is_named:
            named_hits.add(best or p)
    # drop units nested in other units
    keys = sorted(units)
    top = [u for u in keys if not any(u != v and u.startswith(v + "/") for v in keys)]
    sha_paths = collections.defaultdict(list)
    for p, e in cache.items():
        sha_paths[e["sha256"]].append(p)

    def members(u):
        return by_dir[u] if os.path.isdir(u) else [u]

    out = []
    for u in top:
        mem = members(u)
        mset = set(mem)
        freed = 0
        shared = 0
        for s in {cache[p]["sha256"] for p in mem}:
            if all(q in mset for q in sha_paths[s]):
                freed += cache[sha_paths[s][0]]["size"]
            else:
                shared += cache[sha_paths[s][0]]["size"]
        ws = [grade[p] for p in mem if p in grade]
        g = "strong" if any(w["ref"] == "strong" for w in ws) else "weak" if any(w["ref"] == "weak" for w in ws) else \
            "hist" if any(w["ref"] == "hist" for w in ws) else "none"
        ex = next((w for w in ws if w["ref"] == g), ws[0] if ws else None)
        tag = next((t for rx, t in NAMED if rx.search(u)), None)
        sup = next((t for rx, t in SUPERSEDED if rx.search(u) or any(rx.search(os.path.basename(p)) for p in mem if p in grade)), None)
        out.append(dict(unit=u, files=len(mem), freed=freed, shared=shared, grade=g, key=ex["key"] if ex else "",
                        source=ex["source"] if ex else "", named=tag or "", superseded=sup or ""))
    out.sort(key=lambda x: -x["freed"])
    json.dump(out, open(f"{OUT}/b_units.json", "w"), indent=1, ensure_ascii=False)
    tot = collections.Counter()
    for x in out:
        tot[(x["grade"], bool(x["superseded"]), bool(x["named"]))] += x["freed"]
    for k, v in sorted(tot.items(), key=lambda kv: -kv[1]):
        print(k, round(v / 2**30, 2), "GiB")
    print("units", len(out))


if __name__ == "__main__":
    main()
