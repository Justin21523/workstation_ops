#!/usr/bin/env python3
"""M4A1 step 1: which custom node is used by whom.  Sources:
  h3-studio : repo resources/workflow_sets/*.json + H3_STUDIO_WORKFLOW_TEMPLATE_ROOT (MiniMax_H3_Custom/*.json)
  acceptance: ops/acceptance/*.json (API format)
  user      : comfyui/user/default/workflows/**/*.json (UI format) that are still valid = every referenced model file exists
class_type -> module via the running old ComfyUI /object_info (saved)."""
import glob, json, os, re, collections
OUT = "/mnt/c/ai_projects/workstation_ops/m4a1"
OI = json.load(open(f"{OUT}/object_info_old.json"))
mod = {k: v.get("python_module", "?") for k, v in OI.items()}
idx = set()
for root, _, files in os.walk("/mnt/c/ai_models"):
    idx.update(files)
MODEL_RE = re.compile(r"\.(safetensors|gguf|ckpt|pt|pth|bin|onnx|sft|pkl)$", re.I)
FRONT = {"Reroute", "Note", "MarkdownNote", "PrimitiveNode", "Label (rgthree)", "Fast Groups Muter (rgthree)"}

def ui_nodes(wf):
    ns = list(wf.get("nodes", []))
    for sg in (wf.get("definitions", {}) or {}).get("subgraphs", []) or []:
        ns += sg.get("nodes", [])
    return ns

def classes_models(path):
    wf = json.load(open(path, encoding="utf-8"))
    classes, models = set(), set()
    if "nodes" in wf and isinstance(wf["nodes"], list):          # UI format
        sgids = {sg.get("id") for sg in (wf.get("definitions", {}) or {}).get("subgraphs", []) or []}
        for n in ui_nodes(wf):
            t = n.get("type")
            if t and t not in FRONT and t not in sgids: classes.add(t)
            for v in n.get("widgets_values") or []:
                if isinstance(v, str) and MODEL_RE.search(v): models.add(v)
    else:                                                          # API format
        for n in wf.values():
            if isinstance(n, dict) and "class_type" in n:
                classes.add(n["class_type"])
                for v in (n.get("inputs") or {}).values():
                    if isinstance(v, str) and MODEL_RE.search(v): models.add(v)
    return classes, models

def missing(models):
    return sorted(m for m in models if os.path.basename(m.replace("\\", "/")) not in idx)

R = collections.defaultdict(lambda: collections.defaultdict(set))   # custom dir -> user group -> files
workflows = []
def add(group, path):
    try: c, m = classes_models(path)
    except Exception as e:
        workflows.append({"group": group, "file": path, "error": str(e)[:100]}); return
    miss = missing(m)
    valid = not miss
    workflows.append({"group": group, "file": path, "classes": len(c), "models": len(m), "missing_models": miss[:6], "valid": valid,
                      "unknown_classes": sorted(x for x in c if x not in mod)})
    if not valid: return
    for cls in c:
        md = mod.get(cls, "?")
        if md.startswith("custom_nodes."): R[md.split(".")[1]][group].add(os.path.relpath(path, "/mnt/c"))

for p in glob.glob("/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/resources/workflow_sets/*.json"): add("h3-studio", p)
for p in glob.glob("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom/*.json"): add("h3-studio", p)
for p in glob.glob("/mnt/c/ai_tools/ops/acceptance/*.json"): add("acceptance", p)
for p in glob.glob("/mnt/c/ai_tools/comfyui/user/default/workflows/**/*.json", recursive=True):
    if "/MiniMax_H3_Custom/" in p: continue
    add("user-workflow", p)
dirs = sorted(d for d in os.listdir("/mnt/c/ai_tools/comfyui/custom_nodes") if os.path.isdir(f"/mnt/c/ai_tools/comfyui/custom_nodes/{d}") and d != "__pycache__")
res = {}
for d in dirs:
    g = R.get(d, {})
    res[d] = {"used_by": sorted(g.keys()), "n_files": {k: len(v) for k, v in g.items()}, "nodes_in_object_info": sum(1 for v in mod.values() if v == f"custom_nodes.{d}")}
json.dump({"custom_nodes": res, "workflows": workflows}, open(f"{OUT}/node_usage.json", "w"), indent=1, ensure_ascii=False)
for d, v in res.items(): print(f"{d:40s} nodes={v['nodes_in_object_info']:4d} used_by={v['used_by']} {v['n_files']}")
print(); nv = sum(1 for w in workflows if w.get("valid")); print("workflows total", len(workflows), "valid", nv, "retired/invalid", len(workflows) - nv)
for w in workflows:
    if w["group"] != "user-workflow": print(w["group"], os.path.basename(w["file"]), "valid" if w.get("valid") else f"INVALID missing={w.get('missing_models')}", "unknown=", w.get("unknown_classes"))
