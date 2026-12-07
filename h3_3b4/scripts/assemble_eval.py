"""Assemble stored Clips with the server's own functions (nothing rendered) and measure the joins.
usage: assemble_eval.py cmp|b3|reg   -> previews/, evidence/joins_<name>.json (then gaps.py adds the VAD gaps)"""
import json, pathlib, shutil, sys, tempfile, types, uuid
from h3_studio.production import episode_assembly as asm
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b4")
O = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b3")
QC = pathlib.Path("/mnt/c/ai_projects/agent_work/h3_qc")


def load(path):
    return {r["label"]: r for r in map(json.loads, path.read_text().splitlines())}


def item(base, row, n):
    video = base / "videos" / f"{row['label']}_try{row['rerolls']}.mp4"
    voice = json.loads((QC / f"{row['candidate_id'].replace('-', '')}.voice.json").read_text())
    duration = float(asm._probe(video)["format"]["duration"])
    start, end = max(voice["speech_in"] - 0.15, 0.0), min(voice["speech_out"] + 0.35, duration)
    return {"clip_index": n, "path": str(video), "duration_sec": duration, "level_clips": True,
            "trim": {"start_sec": round(start, 3), "end_sec": round(end, 3), "removed_head_sec": round(start, 3), "removed_tail_sec": round(duration - end, 3)},
            "speech": {"in": voice["speech_in"], "out": voice["speech_out"], "words": [[w["start"], w["end"]] for w in voice["words"]],
                       "first": row["lines"][0][0], "last": row["lines"][-1][0]}}


def groups(name):
    if name == "cmp":
        rows, out = load(W / "evidence/renders_s1.jsonl"), {}
        for key in dict.fromkeys("_".join(l.split("_")[:-1 if l.endswith("_1") else -2]) for l in rows):
            for scheme in ("X1", "X2"):
                labels = [f"{key}_1"] + sorted(l for l in rows if l.startswith(f"{key}_") and l.endswith(scheme))
                out[f"{key}_{scheme}"] = [(W, rows[l]) for l in labels]
        return out
    base = O if name == "b3" else W
    rows, out = load(base / "evidence/renders_reg.jsonl"), {}
    for label, r in rows.items():
        if r["lines"]:
            out.setdefault(label.rsplit("_", 1)[0], []).append((base, r))
    return out


name = sys.argv[1]
(W / "previews").mkdir(exist_ok=True)
result = {}
for key, members in groups(name).items():
    media = [item(base, row, n) for n, (base, row) in enumerate(members, 1)]
    asm._tighten_speaker_changes(media, 0.25)
    with tempfile.TemporaryDirectory() as tmp:
        settings = types.SimpleNamespace(resolved_episode_export_root=pathlib.Path(tmp))
        output, _ = asm._export(settings, types.SimpleNamespace(episode_number=1), {"media": media}, "PREVIEW", uuid.uuid4())
        target = W / "previews" / f"{name}_{key}.mp4"
        shutil.copyfile(output, target)
    at, parts = 0.0, []
    for m in media:
        t = m["trim"]
        words = [[round(at + max(a - t["start_sec"], 0), 3), round(at + min(b, t["end_sec"]) - t["start_sec"], 3)] for a, b in m["speech"]["words"]]
        length = t["end_sec"] - t["start_sec"]
        parts.append({"start": at, "end": at + length, "words": words, "speaker": m["speech"]["first"]})
        at += length
    joins = []
    for a, b in zip(parts, parts[1:]):
        la, lb = asm._speech_lufs(target, a["words"]), asm._speech_lufs(target, b["words"])
        tail, head = max(a["end"] - a["words"][-1][1], 0.04), max(b["words"][0][0] - b["start"], 0.04)
        va = asm._mean_volume_db(target, start_sec=a["end"] - tail, duration_sec=tail)
        vb = asm._mean_volume_db(target, start_sec=b["start"], duration_sec=head)
        joins.append({"at": round(b["start"], 3), "speaker_change": a["speaker"] != b["speaker"],
                      "speech_lu": None if la is None or lb is None else round(abs(la - lb), 2),
                      "room_db": None if va is None or vb is None else round(abs(va - vb), 2),
                      "word_gap_s": round(tail + head, 3)})
    result[key] = {"file": str(target), "joins": joins}
    print(key, [(j["speech_lu"], j["room_db"], j["word_gap_s"]) for j in joins], flush=True)
(W / f"evidence/joins_{name}.json").write_text(json.dumps(result, indent=1))
