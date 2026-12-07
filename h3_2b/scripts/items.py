"""The videos measured in part 4: H3-2 C0/C6/C7 plus every H3-2b section-3 video (and the C6 sub-factor ones for frame sheets)."""
import json
OUT = "/mnt/c/ai_tools/comfyui/output"
SPEAKERS = {"S1": [], "S3": ["alberto", "luca", "alberto"], "ep1": ["alberto", "luca", "alberto"], "S4": ["luca", "luca"]}


def items(include_parts=False):
    out = []
    for src, path, keep in (("h3_2", "/mnt/c/ai_projects/workstation_ops/h3_2/evidence/results.jsonl", {"C0", "C6", "C7"}),
                            ("h3_2b", "/mnt/c/ai_projects/workstation_ops/h3_2b/evidence/results.jsonl", None)):
        for line in open(path):
            r = json.loads(line)
            if r.get("type") != "render" or r.get("void") or not r.get("video"): continue
            if keep and r["cond"] not in keep: continue
            if src == "h3_2b" and r["set"] == "s8" and not include_parts: continue
            out.append({**r, "src": src, "speakers": SPEAKERS.get(r["set"], ["luca"])})
    return out
