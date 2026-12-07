"""Voice-activity gap actually left at each join of the assembled files, and the summary of all join metrics."""
import json, sys, statistics as st
import numpy as np
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import vi_audio as au
W = "/mnt/c/ai_projects/workstation_ops/h3_3b4"
for name in sys.argv[1:]:
    data = json.load(open(f"{W}/evidence/joins_{name}.json"))
    for key, v in data.items():
        audio = au.load(v["file"])
        step = au.SR // 50
        levels_all = 20 * np.log10(np.sqrt((audio[: len(audio) // step * step].reshape(-1, step) ** 2).mean(1)) + 1e-6)
        quiet = levels_all < np.percentile(levels_all, 95) - 15  # 15 dB under the speech peaks of this file
        runs, k = [], 0
        while k < len(quiet):
            if quiet[k]:
                m = k
                while m < len(quiet) and quiet[m]:
                    m += 1
                runs.append((k / 50, m / 50))
                k = m
            else:
                k += 1
        edges = [0.0] + [j["at"] for j in v["joins"]] + [len(audio) / au.SR]
        floors = []  # room level of each segment: 10th percentile of 20 ms frame levels
        for a, b in zip(edges, edges[1:]):
            part = audio[int(a * au.SR): int(b * au.SR)]
            n = au.SR // 50
            levels = 20 * np.log10(np.sqrt((part[: len(part) // n * n].reshape(-1, n) ** 2).mean(1)) + 1e-6)
            floors.append(float(np.percentile(levels, 10)))
        for k, j in enumerate(v["joins"]):
            j["room_floor_db"] = round(abs(floors[k] - floors[k + 1]), 2)
        for j in v["joins"]:
            near = [b_ - a_ for a_, b_ in runs if a_ <= j["at"] + 0.15 and b_ >= j["at"] - 0.15]
            j["silence_gap_s"] = round(max(near), 3) if near else 0.0
            j.pop("vad_gap_s", None)
    json.dump(data, open(f"{W}/evidence/joins_{name}.json", "w"), indent=1)
    js = [j for v in data.values() for j in v["joins"]]
    for label, field, limit in (("speech LU", "speech_lu", 3), ("room dB (edge window)", "room_db", 6), ("room floor dB", "room_floor_db", 6), ("word gap s", "word_gap_s", None), ("silence gap s", "silence_gap_s", None)):
        for change in (True, False):
            x = [j[field] for j in js if j[field] is not None and j["speaker_change"] is change]
            if x:
                print(name, label, "speaker-change" if change else "same-speaker", "n", len(x), "median", round(st.median(x), 2), "min", min(x), "max", max(x),
                      f"over{limit} {sum(i > limit for i in x)}" if limit else "")
