"""Join loudness and pre-speech gap of the assemblies the server built during the regression."""
import json, pathlib
from h3_studio.production import episode_assembly as asm
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b3")
state = json.loads((W / "evidence/state_reg.json").read_text())
rows = {r["label"]: r for r in map(json.loads, (W / "evidence/renders_reg.jsonl").read_text().splitlines())}
out = {}
for key, v in state.items():
    if not (isinstance(v, dict) and v.get("assembly", {}).get("status") == "PASSED"):
        continue
    trims = v["assembly"]["trims"]
    path = W / "previews" / f"{key}.mp4"
    at, jumps = 0.0, []
    for t in trims[:-1]:
        at += t["end_sec"] - t["start_sec"]
        a, b = asm._mean_volume_db(path, start_sec=at - 0.5, duration_sec=0.5), asm._mean_volume_db(path, start_sec=at, duration_sec=0.5)
        jumps.append(round(abs(a - b), 2))
    gaps = []
    for n, t in enumerate(trims, 1):
        final = rows[f"{key}_{n}"]["final"]
        gaps.append(round(final["speech_in"] - t["start_sec"], 3) if final.get("speech_in") is not None and t else None)
    out[key] = {"joins_db": jumps, "gap_before_speech_s": gaps, "head_removed_s": [t["removed_head_sec"] for t in trims]}
    print(key, out[key])
j = [x for v in out.values() for x in v["joins_db"]]
print("joins", len(j), "max", max(j), "over6", sum(x > 6 for x in j), "max gap", max(g for v in out.values() for g in v["gap_before_speech_s"] if g is not None))
(W / "evidence/joins_reg.json").write_text(json.dumps(out, indent=1))
