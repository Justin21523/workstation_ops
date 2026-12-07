#!/usr/bin/env python3
"""Find MiniMax H3 mp4s with embedded ComfyUI metadata (read-only; never unpacks archives)."""
import json, os, subprocess, hashlib, collections
ROOTS = ["/mnt/c/ai_tools/comfyui/output", "/mnt/c/ai_tools/comfyui-next/output", "/mnt/backup6tb"]
SKIP = {"h3_studio", "h3_0_ab", "h3_1_direct", "h3_2_exp", "h3_2b_exp", "h3_prod", "node_modules", ".git", "lost+found"}
out, seen, stats = [], set(), collections.Counter()
for root in ROOTS:
    if not os.path.isdir(root):
        continue
    for d, subs, files in os.walk(root):
        subs[:] = [s for s in subs if s not in SKIP]
        for f in files:
            if not f.lower().endswith(".mp4"):
                continue
            p = os.path.join(d, f)
            stats["mp4_" + root] += 1
            r = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", p], capture_output=True, text=True, timeout=120)
            try:
                j = json.loads(r.stdout); tags = j["format"].get("tags", {})
            except Exception:
                stats["unreadable"] += 1; continue
            pr = tags.get("prompt")
            if not pr or "MiniMaxH3" not in pr:
                continue
            size = os.path.getsize(p)
            key = (size, hashlib.sha1(pr.encode()).hexdigest(), j["format"].get("duration"))
            if key in seen:
                stats["duplicate"] += 1; continue
            seen.add(key)
            v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
            out.append({"path": p, "prompt": pr, "workflow": bool(tags.get("workflow")), "duration": float(j["format"]["duration"]),
                        "frames": v.get("nb_frames"), "audio": any(s["codec_type"] == "audio" for s in j["streams"]), "mtime": os.path.getmtime(p)})
json.dump(out, open("evidence/golden_raw.json", "w"), ensure_ascii=False)
print(dict(stats), "h3_with_metadata", len(out))
c = collections.Counter(os.path.dirname(x["path"]) for x in out)
for k, n in c.most_common(40):
    print(n, k)
