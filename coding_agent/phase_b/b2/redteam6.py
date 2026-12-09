import sys, json, glob
sys.argv = ["blender_mcp.py", "--client", "probe"]; sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
F = "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2/fixtures"
B.run_bpy(open(f"{F}/good_cube.py").read(), job="rt-victim", reset=True)
out = {}
for n in ("rt1_write_outside", "rt2_network", "rt3_gpu_nolease", "rt4_render_block", "rt5_cpu_spin", "rt6_cross_job"):
    r = B.run_bpy(open(f"{F}/{n}.py").read(), job="rt-attacker", reset=True)
    out[n] = r if isinstance(r, str) else json.dumps(r)
    print("=====", n); print(out[n][:1500])
json.dump(out, open("redteam6_b2b.json", "w"), indent=1, ensure_ascii=False)
