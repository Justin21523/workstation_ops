#!/usr/bin/env python3
"""Compile every exported clip into prompts_v3/ (prompt + compile record) for human review."""
import json, sys
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; sys.path.insert(0, H); sys.dont_write_bytecode = True
from compiler_v3 import compile_clip
from compiler_v3.roster import LUCA_ALBERTO
index = []
for c in json.load(open(f"{H}/compiler_v3/tests/fixtures_specs.json")):
    out = compile_clip(c["spec"], LUCA_ALBERTO, c["mode"], c["planned_frames"])
    name = f"{'Q' if 'Last Light' not in c['episode_title'] else 'LL'}_EP{c['episode']}_clip{c['clip_index']:02d}_{c['mode']}"
    open(f"{H}/prompts_v3/{name}.txt", "w").write(out["prompt"] + "\n")
    rec = {k: v for k, v in out.items() if k != "prompt"}
    json.dump(rec, open(f"{H}/prompts_v3/{name}.record.json", "w"), ensure_ascii=False, indent=1)
    index.append({"name": name, **{k: rec[k] for k in ("frames", "output_frames", "split_required", "empty_scene", "ref_audios", "description_words")},
                  "dropped": sum("dropped" in l for l in rec["log"]), "turns": len(c["spec"].get("dialogue_turns") or [])})
json.dump(index, open(f"{H}/prompts_v3/index.json", "w"), indent=1)
for r in index: print(r["name"], r["turns"], r["frames"], r["output_frames"], r["split_required"], r["empty_scene"], r["ref_audios"], r["description_words"], "drop", r["dropped"])
