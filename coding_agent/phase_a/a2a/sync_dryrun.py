"""Read-only dry-run of drive-git-sync for coding_agent/: which files would be pushed / pulled (no writes to Drive or repo)."""
import sys, os, json, collections
sys.path.insert(0, "/mnt/c/ai_tools/drive-git-sync")
import sync_bridge as sb
ROOT = "/mnt/c/ai_projects/workstation_ops"
svc = sb.get_service(); d = sb.Drive(svc); p = sb.Project(d, ROOT, "ai-workstation")
PFX = "coding_agent/"
push = [f for f in p.local_files() if f.startswith(PFX)]
pull, pull_unchanged_skipped, push_only_skipped = [], 0, []
PUSH_ONLY = "coding_agent/" in open("/mnt/c/ai_tools/drive-git-sync/sync_bridge.py").read() and 'rel.startswith("coding_agent/")' in open("/mnt/c/ai_tools/drive-git-sync/sync_bridge.py").read()  # mirrors the real pull() skip
for prefix, it in d.walk(p.root_id):
    name = it["name"] + (".md" if it["mimeType"] == sb.GDOC and not it["name"].endswith(".md") else "")
    rel = (prefix + name)
    if not rel.startswith(PFX) or sb.excluded(rel): continue
    if PUSH_ONLY and rel.startswith(PFX): push_only_skipped.append(rel); continue
    m = p.manifest.get(rel)
    if m and m.get("drive_id") == it["id"] and m.get("drive_mtime") == it["modifiedTime"]: pull_unchanged_skipped += 1; continue
    pull.append(rel + (" [GDOC]" if it["mimeType"] == sb.GDOC else ""))
def cat(lst):
    c = collections.Counter()
    for r in lst:
        parts = r.split(" ")[0].split("/")
        k = next((x for x in parts if x in {"runs","rerun_debug","invalid","clean","clean_mut","backup"}), "other")
        c[k] += 1
    return dict(c)
out = {"pull_skip_rule_present_in_sync_bridge": PUSH_ONLY, "pull_skipped_push_only": sorted(push_only_skipped), "push_total": len(push), "push_by_dir": cat(push), "pull_would_download": len(pull), "pull_by_dir": cat(pull), "pull_unchanged": pull_unchanged_skipped,
       "reports_in_push": sorted(f for f in push if f.endswith(("_report.md", "result.json", "AGENTS.md"))),
       "reports_pull_candidates": sorted(x for x in pull if "_report.md" in x or "result.json" in x or "AGENTS.md" in x)}
print(json.dumps(out, ensure_ascii=False, indent=1))
