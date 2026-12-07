#!/usr/bin/env python3
"""Aggregate speaker.json: per (src,set,cond,line) similarity to both references, who-is-closer accuracy, unscripted-speech similarity."""
import json, collections, statistics as st
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
d = json.load(open(f"{H}/evidence/speaker.json"))
g = collections.defaultdict(list); extra = collections.defaultdict(list); gap = []
for r in d["items"]:
    k = (r["src"], r["set"], r["cond"])
    for i, s in enumerate(r["sentences"]):
        g[k + (i,)].append(s)
    if r["unscripted"] and "sim" in r["unscripted"]: extra[k].append(r["unscripted"]["sim"])
    if r["set"] == "S4":
        a, b = r["sentences"]
        gap.append({"idx": r["idx"], "line1_end": a.get("end"), "line2_start": b.get("start"), "unscripted_words": (r["unscripted"] or {}).get("words", [])})
rows = []
for k, ss in sorted(g.items()):
    m = [s for s in ss if "sim" in s]
    if not m: continue
    spk = ss[0]["speaker"]; other = "alberto" if spk == "luca" else "luca"
    rows.append({"src": k[0], "set": k[1], "cond": k[2], "line": k[3] + 1, "speaker": spk, "text": ss[0]["text"][:30], "n": len(m), "of": len(ss),
                 "sim_own": round(st.mean(s["sim"][spk] for s in m), 3), "sim_own_min": min(s["sim"][spk] for s in m), "sim_other": round(st.mean(s["sim"][other] for s in m), 3),
                 "closer_to_own": sum(s["sim"][spk] > s["sim"][other] for s in m), "mean_seconds": round(st.mean(s["sim"]["seconds"] for s in m), 2)})
ex = [{"src": k[0], "set": k[1], "cond": k[2], "n": len(v), "luca": round(st.mean(x["luca"] for x in v), 3), "alberto": round(st.mean(x["alberto"] for x in v), 3)} for k, v in sorted(extra.items())]
json.dump({"calibration": d["calibration"], "lines": rows, "unscripted": ex, "s4_gap": gap}, open(f"{H}/evidence/speaker_summary.json", "w"), indent=1)
for r in rows: print(f"{r['src']:5} {r['set']:5} {r['cond']:4} L{r['line']} {r['speaker']:7} n={r['n']}/{r['of']} own={r['sim_own']:.3f}(min {r['sim_own_min']:.3f}) other={r['sim_other']:.3f} closer={r['closer_to_own']}/{r['n']} {r['mean_seconds']}s {r['text']}")
print("unscripted", *ex, sep="\n ")
print("s4", *gap, sep="\n ")
