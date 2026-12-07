import json, collections, pathlib
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b/evidence")
renders = [json.loads(l) for l in (W / "renders.jsonl").read_text().splitlines()]
asr = json.loads((W / "asr.json").read_text()); spk = json.loads((W / "speaker.json").read_text())["lines"]
mouth = json.loads((W / "mouth.json").read_text()) if (W / "mouth.json").exists() else {}
groups = collections.OrderedDict()
for r in renders:
    g = groups.setdefault(r["group"], {"n": 0, "text_pass": 0, "lines": collections.Counter(), "by_speaker": collections.Counter(), "clips_all_correct": 0, "verdicts": []})
    k = r["label"]; g["n"] += 1; g["text_pass"] += asr[k]["verdict"] == "PASS"; g["verdicts"].append(asr[k]["verdict"])
    v = [spk[f"{k}#{i}"] for i in range(len(r["lines"]))]
    for line in v:
        g["lines"][line["verdict"]] += 1; g["by_speaker"][f"{line['speaker']}:{line['verdict']}"] += 1
    g["clips_all_correct"] += bool(v) and all(x["verdict"] == "correct" for x in v)
for name, g in groups.items():
    print(name, "n", g["n"], "text", g["text_pass"], "voice", dict(g["lines"]), "clips_ok", g["clips_all_correct"], dict(g["by_speaker"]))
m = collections.Counter()
for key, rec in mouth.items():
    cell = "_".join(key.split("_")[1:3])
    own = {"luca": "left", "alberto": "right"}
    yl = rec["yellow_below"]
    for line in rec["lines"]:
        a = line[own[line["speaker"]]]; b = line["right" if own[line["speaker"]] == "left" else "left"]
        if a["motion"] is None or b["motion"] is None or min(a["coverage"], b["coverage"]) < 0.5: v = "unjudged"
        elif a["motion"] > 1.3 * b["motion"]: v = "right_face"
        elif b["motion"] > 1.3 * a["motion"]: v = "other_face"
        else: v = "unclear"
        m[(cell, line["speaker"], v)] += 1
print("sides yellow:", collections.Counter("alberto_right" if (r["yellow_below"]["right"] or 0) > (r["yellow_below"]["left"] or 0) else "alberto_left" for r in mouth.values()))
for k in sorted(m): print("mouth", k, m[k])
json.dump({n: {**g, "lines": dict(g["lines"]), "by_speaker": dict(g["by_speaker"])} for n, g in groups.items()}, open(W / "summary_voice.json", "w"), indent=1)
