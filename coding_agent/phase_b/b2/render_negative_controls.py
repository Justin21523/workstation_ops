"""Negative controls for the render verifier (updated for the async/per-job layout): (1) render with NO gpu-lease / NO --gpu (llvmpipe) must FAIL;
(2) synthetic black / blank / AMD-marker inputs must FAIL; (3) good synthetic input passes."""
import sys, json, subprocess
sys.argv = ["blender_mcp.py", "--client", "probe"]; sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
out = {}
cmd, jd, sb, name = B._cmd("render_views", "good", "render_views.py", {"outdir": "/work/tool_out/create-probe-good/renders_nogpu", "resolution": 128}, "scene.blend", False, 120, 0, True)
B._access(name, +1)
try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=200, stdin=subprocess.DEVNULL)
finally: B._access(name, -1)
tags = B._tags(r.stdout); gi = tags.get("GPU_INFO") or {}; rs = tags.get("RENDER_STATS") or {}
out["no_gpu_render"] = {"gpu": gi, "problems": B.verify_render({"rc": r.returncode}, r.stdout + r.stderr, gi, rs, sb, jd)}
fake = {"vendor": "NVIDIA Corporation", "renderer": "NVIDIA GeForce RTX 5080"}
mk = lambda **k: {"views": {v: {"path": f"{jd}/renders/{v}.png", "max": 0.5, "nonblack_fraction": 1.0, "std": 0.1, **k} for v in ("front", "side", "back", "three_quarter")}}
ok_res = {"rc": 0, "lease": {"id": 1}}
out["black_views"] = B.verify_render(ok_res, "", fake, mk(max=0.0, nonblack_fraction=0.0))
out["blank_views"] = B.verify_render(ok_res, "", fake, mk(std=0.0))
out["amd_marker"] = B.verify_render(ok_res, "GPU: AMD Radeon RX (radeonsi)", fake, mk())
out["good_synthetic"] = B.verify_render(ok_res, "ok", fake, mk())
out["pass"] = bool(out["no_gpu_render"]["problems"]) and all(out[k] for k in ("black_views", "blank_views", "amd_marker")) and out["good_synthetic"] == []
print(json.dumps(out, indent=1)); json.dump(out, open("render_negative_controls.json", "w"), indent=1)
