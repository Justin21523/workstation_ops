"""ASR with word times on the untrimmed audio; which script words end up inside the trimmed 22 frames?"""
import json, re, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import vi_audio as au
W = "/mnt/c/ai_projects/workstation_ops/h3_3b3"
CUT = 22 / 24
norm = lambda s: re.sub(r"[^a-z0-9']", "", s.lower())
head = {x["name"]: x for x in json.load(open(W + "/evidence/head_check.json"))}
out = {}
for name, path in json.load(open(W + "/evidence/decoded.json")).items():
    item = head[name]
    words = [(norm(w["word"]), round(w["start"], 2), round(w["end"], 2)) for w in au.words(au.load(path)) if norm(w["word"])]
    first = item["script_head"][0]
    at = next((w for w in words if w[0] == first), None)
    lost = [w for w in words if (w[1] + w[2]) / 2 < CUT]
    out[name] = {"role": item["role"], "missing_in_saved": item["head_missing_padded"], "words_inside_cut": [w[0] for w in lost],
                 "first_word_start": words[0][1] if words else None, "first_script_word_found": bool(at), "head": words[:5]}
    print(name, item["role"], "saved_missing", item["head_missing_padded"], "| in-cut:", [w[0] for w in lost], "| first", words[:3], flush=True)
json.dump(out, open(W + "/evidence/full_asr.json", "w"), indent=1)
