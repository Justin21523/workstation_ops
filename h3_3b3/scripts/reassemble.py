"""Section 5: re-assemble H3-3b2 Clips (no rendering) with the live assembly code; measure every join before/after."""
import json, sys, uuid, shutil, pathlib, collections
from types import SimpleNamespace
from h3_studio.production import episode_assembly as asm
P, W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b2"), pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b3")
state = json.loads((P / "evidence/state.json").read_text())
rows = {r["label"]: r for r in map(json.loads, (P / "evidence/renders.jsonl").read_text().splitlines())}
scores = json.loads((W / "evidence/rescore_text.json").read_text())
PRE, POST = 0.15, 0.35


def joins(path, lengths):
    at, out = 0.0, []
    for length in lengths[:-1]:
        at += length
        a = asm._mean_volume_db(path, start_sec=max(at - 0.5, 0), duration_sec=0.5)
        b = asm._mean_volume_db(path, start_sec=at, duration_sec=0.5)
        out.append(round(abs(a - b), 2))
    return out


result = {}
for key, value in state.items():
    if not (isinstance(value, dict) and value.get("assembly", {}).get("status") == "PASSED") or len(value.get("segments", [])) < 2:
        continue
    media, lengths, gaps = [], [], []
    for n in range(1, len(value["segments"]) + 1):
        row = rows[f"{key}_{n}"]
        name = f"{key}_{n}_try{row['rerolls']}"
        path = P / "videos" / f"{name}.mp4"
        duration = float(asm._probe(path)["format"]["duration"])
        s = scores[name]
        start, end = max(s["speech_in"] - PRE, 0.0), min(s["speech_out"] + POST, duration)
        media.append({"clip_index": n, "path": str(path), "trim": {"start_sec": round(start, 3), "end_sec": round(end, 3)}, "level_clips": True})
        lengths.append(end - start)
        gaps.append(round(s["speech_in"] - start, 3))
    settings = SimpleNamespace(resolved_episode_export_root=W / "work" / "reassembly")
    output, _ = asm._export(settings, SimpleNamespace(episode_number=1), {"media": media}, "PREVIEW", uuid.uuid4())
    shutil.copyfile(output, W / "previews" / f"b2_{key}.mp4")
    old = [t["end_sec"] - t["start_sec"] for t in value["assembly"]["trims"]]
    real = [float(asm._probe(output)["format"]["duration"])]
    result[key] = {"old_joins_db": joins(P / "previews" / f"{key}.mp4", old), "new_joins_db": joins(output, lengths),
                   "lead_silence_before_speech_s": gaps, "expected_s": round(sum(lengths), 2), "actual_s": round(real[0], 2),
                   "gains": [m["leveling"] for m in media]}
    print(key, "old", result[key]["old_joins_db"], "new", result[key]["new_joins_db"], "dur", result[key]["expected_s"], result[key]["actual_s"], flush=True)
old = [x for v in result.values() for x in v["old_joins_db"]]
new = [x for v in result.values() for x in v["new_joins_db"]]
print("joins", len(new), "old max", max(old), "over6", sum(x > 6 for x in old), "| new max", max(new), "over6", sum(x > 6 for x in new), "median", sorted(new)[len(new) // 2])
(W / "evidence/reassembly.json").write_text(json.dumps(result, indent=1))
