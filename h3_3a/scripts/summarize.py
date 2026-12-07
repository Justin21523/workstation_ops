#!/usr/bin/env python3
"""Aggregate text verdicts, person detector, vision reading and mouth attribution into evidence/summary.json."""
import collections, json, statistics
E = "/mnt/c/ai_projects/workstation_ops/h3_3a/evidence"
p, v, mo = (json.load(open(f"{E}/{n}.json")) for n in ("persons", "vlm", "mouth"))
r = [x for x in map(json.loads, open(f"{E}/results.jsonl")) if x.get("type") == "render"]
text = collections.defaultdict(collections.Counter)
for x in r: text[x["set"]][x["verdict"]] += 1
groups = collections.defaultdict(list)
for k in p: groups[k.rsplit("_", 1)[0]].append(k)
vis = {}
for g, ks in sorted(groups.items()):
    V = [v[k] for k in ks]
    vis[g] = {"n": len(ks), "videos_with_person_detected": sum(p[k]["frames_with_person"] > 0 for k in ks),
              "median_person_height": round(statistics.median([h for k in ks for f in p[k]["heights"] for h in f] or [0]), 2),
              "vlm_warm_evening": sum(x["warm_golden_evening_light"] for x in V), "vlm_extra_people": sum(x["extra_unexpected_people"] for x in V),
              "vlm_A_left_B_right": sum(x["boy_a_side"] == "left" and x["boy_b_side"] == "right" for x in V)}
mouth = {}
for k, rec in mo.items():
    lines = []
    for l in rec["lines"]:
        expect = "left" if l["speaker"] == "luca" else "right"      # v3 default blocking; C0 is read from shirt colour below
        if k.startswith("c0_"):
            expect = "right" if (rec["yellow_below"]["right"] or 0) > (rec["yellow_below"]["left"] or 0) else "left"
            if l["speaker"] == "luca": expect = "left" if expect == "right" else "right"
        a, b = l["left"]["motion"], l["right"]["motion"]
        if min(l["left"]["coverage"], l["right"]["coverage"]) < 0.5 or a is None or b is None: got = "undetermined"
        elif max(a, b) < 1.5 * min(a, b): got = "ambiguous"
        else: got = "left" if a > b else "right"
        lines.append({"text": l["text"], "speaker": l["speaker"], "expected_side": expect, "moving_side": got,
                      "result": got if got in ("undetermined", "ambiguous") else ("match" if got == expect else "other_face")})
    mouth[k] = lines
tally = collections.defaultdict(collections.Counter)
for k, ls in mouth.items():
    for l in ls: tally[k.rsplit("_", 1)[0]][(l["speaker"], l["result"])] += 1
out = {"renders": len(r), "text": {k: dict(c) for k, c in text.items()}, "visual": vis, "mouth": mouth,
       "mouth_tally": {g: {f"{s}:{res}": n for (s, res), n in c.items()} for g, c in tally.items()}}
json.dump(out, open(f"{E}/summary.json", "w"), indent=1)
for g, x in vis.items(): print(g, x)
print(out["mouth_tally"])
for k, ls in mouth.items(): print(k, [(l["speaker"][0], l["result"]) for l in ls])
