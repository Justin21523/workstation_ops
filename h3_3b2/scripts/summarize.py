"""Tables from renders.jsonl + autoreroll.jsonl. 'before' = QC of the first render of a Clip, 'after' = the final one."""
import json, collections
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"
rows = [json.loads(l) for l in open(f"{W}/evidence/renders.jsonl")]
state = json.load(open(f"{W}/evidence/state.json"))
qc = collections.defaultdict(list)
for l in open("/mnt/c/ai_projects/agent_work/h3_qc/autoreroll.jsonl"):
    r = json.loads(l); qc[r["candidate_id"]].append(r)
manual = state.get("manual_reroll", {})
for r in rows:
    if r["label"] in manual:  # the first render happened before the runner recorded this Clip
        m = manual[r["label"]]
        r["first"] = qc[m["original"]][0]; r["rerolls"] += 1


def turns(item):
    return item.get("turns") or []


def rate(items):
    c = collections.Counter()
    for item in items:
        for t in turns(item):
            if t["verdict"] == "human_review":
                c["short"] += 1
            else:
                c["total"] += 1; c["ok"] += t["verdict"] == "PASS"; c[t["verdict"]] += 1
    return dict(c)


out = {"renders": sum(1 + r["rerolls"] for r in rows), "groups": {}}
for group in dict.fromkeys(r["group"] for r in rows):
    g = [r for r in rows if r["group"] == group]
    first, last = [r["first"] for r in g], [r["final"] for r in g]
    out["groups"][group] = {
        "clips": len(g), "renders": sum(1 + r["rerolls"] for r in g), "rerolls": sum(r["rerolls"] for r in g),
        "text_before": dict(collections.Counter(i["text"] for i in first)), "text_after": dict(collections.Counter(i["text"] for i in last)),
        "voice_lines_before": rate(first), "voice_lines_after": rate(last),
        "people_before": dict(collections.Counter(i.get("people") for i in first if i.get("people") not in (None, "n/a"))),
        "people_after": dict(collections.Counter(i.get("people") for i in last if i.get("people") not in (None, "n/a"))),
        "problems": [{"label": r["label"], "text": r["final"]["text"], "voice": r["final"]["voice"], "asr": r["final"]["asr"],
                      "lines": r["lines"], "turns": [(t["speaker"], t["verdict"], t.get("margin"), t.get("seconds")) for t in turns(r["final"])]}
                     for r in g if r["final"]["text"] != "PASS" or r["final"]["voice"] == "FAIL"]}
main = [r for r in rows if r["group"] in ("D1", "D2", "D3", "D4")]
out["D1_D4_voice_before"], out["D1_D4_voice_after"] = rate([r["first"] for r in main]), rate([r["final"] for r in main])
margins = [t["margin"] for r in main for t in turns(r["first"]) if t["verdict"] != "human_review" and "margin" in t]
out["D1_D4_margin_min_median"] = [min(margins), sorted(margins)[len(margins) // 2]] if margins else None
out["assemblies"] = {k: v.get("assembly") for k, v in state.items() if isinstance(v, dict) and "assembly" in v}
json.dump(out, open(f"{W}/evidence/summary.json", "w"), indent=1)
for k, v in out["groups"].items():
    print(k, {x: v[x] for x in v if x != "problems"})
    for p in v["problems"]:
        print("    ", p["label"], p["text"], p["voice"], repr(p["asr"]), p["turns"])
print("D1-D4 before", out["D1_D4_voice_before"], "after", out["D1_D4_voice_after"], "margins", out["D1_D4_margin_min_median"])
for k, a in out["assemblies"].items():
    print(k, a["status"], a["duration"], [t and (t["removed_head_sec"], t["removed_tail_sec"]) for t in a["trims"]])
