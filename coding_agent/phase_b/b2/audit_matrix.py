"""B2a 4a: deterministic audit fixtures -> expected verdicts (run through blender_mcp.audit_mesh, i.e. the real sandboxed Blender call)."""
import sys, json
sys.argv = ["blender_mcp.py", "--client", "probe"]; sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
F = "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2/fixtures"
CASES = [("good_cube.py", "m-good", "PASS", {}), ("flipped_cube.py", "m-flipped", "FAIL", {}), ("nonmanifold.py", "m-nonman", "FAIL", {}),
         ("dups_degen.py", "m-dups", "FAIL", {}), ("dups_degen.py", "m-limit", "FAIL", {"max_faces": 5}), ("ngon_scale.py", "m-ngon", "PASS", {})]
out = []
for fx, job, expect, kw in CASES:
    B.run_bpy(open(f"{F}/{fx}").read(), job=job, reset=True)
    a = json.loads(B.audit_mesh(job=job, **kw))["audit"]
    out.append({"fixture": fx, "job": job, "expected": expect, "verdict": a["verdict"], "match": a["verdict"] == expect,
                "items": [f'{i["level"]}:{i["dim"]}:{i["msg"]}' for i in a["items"]]})
print(json.dumps(out, indent=1, ensure_ascii=False)); json.dump(out, open("audit_matrix.json", "w"), indent=1, ensure_ascii=False)
print("ALL_MATCH" if all(x["match"] for x in out) else "MISMATCH")
