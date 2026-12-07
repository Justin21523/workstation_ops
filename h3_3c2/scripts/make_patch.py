"""Build an h3-apply-patch folder from overlay (new state) vs the live repo (current state).
usage: make_patch.py <name> <test_relpath_under_repo> <summary_file> <modified_rel...> -- <new_rel...>"""
import difflib
import hashlib
import json
import os
import sys

REPO = "/mnt/c/ai_projects/minimax-h3-comfyui"
OV = os.environ.get("OV_DIR") or "/mnt/c/ai_projects/workstation_ops/h3_3c2/overlay"
OUT = "/mnt/c/ai_tools/agent/h3-patches"

name, test, summary = sys.argv[1:4]
rest = sys.argv[4:]
mod, new = (rest[: rest.index("--")], rest[rest.index("--") + 1 :]) if "--" in rest else (rest, [])
sha = lambda b: hashlib.sha256(b).hexdigest()
ov = lambda rel: f"{OV}/{rel[len('backend/'):]}"
parts, before, after = [], {}, {}
for rel in mod:
    a = open(f"{REPO}/{rel}", "rb").read()
    b = open(ov(rel), "rb").read()
    before[rel], after[rel] = sha(a), sha(b)
    d = list(difflib.unified_diff(a.decode().splitlines(True), b.decode().splitlines(True), f"a/{rel}", f"b/{rel}"))
    assert d, f"no change in {rel}"
    parts.append(f"diff --git a/{rel} b/{rel}\n" + "".join(d))
for rel in new:
    assert not os.path.exists(f"{REPO}/{rel}"), rel
    b = open(ov(rel), "rb").read()
    d = list(difflib.unified_diff([], b.decode().splitlines(True), "/dev/null", f"b/{rel}"))
    parts.append(f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n" + "".join(d))
os.makedirs(f"{OUT}/{name}", exist_ok=False)
patch = "".join(p if p.endswith("\n") else p + "\n" for p in parts)
open(f"{OUT}/{name}/change.patch", "w").write(patch)
open(f"{OUT}/{name}/SUMMARY.txt", "w").write(open(summary).read())
json.dump(
    {"patch_sha256": sha(patch.encode()), "before": before, "after": after, "new_files": new, "test": test},
    open(f"{OUT}/{name}/manifest.json", "w"),
    indent=1,
)
print(name, "files:", len(mod), "new:", len(new), "patch lines:", patch.count("\n"))
