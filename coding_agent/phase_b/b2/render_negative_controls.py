"""B2a 4b negative controls for the render verifier: (1) render with NO gpu-lease / NO --gpu (llvmpipe) must FAIL;
(2) synthetic black / blank view stats must FAIL; (3) the real gpu path must PASS."""
import sys, json, os
sys.argv = ["blender_mcp.py", "--client", "probe"]
sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
B._setup()
out = {}
res, text = B._run("render_views", "good", "render_views.py", {"outdir": f"{B.SB_ROOT}/good/renders_nogpu", "resolution": 128}, "scene.blend", gpu=False, timeout=120)
gi = res["tags"].get("GPU_INFO") or {}; rs = res["tags"].get("RENDER_STATS") or {}
out["no_gpu_render"] = {"gpu": gi, "problems": B.verify_render(res, text, gi, rs)}
fake = {"vendor": "NVIDIA Corporation", "renderer": "NVIDIA GeForce RTX 5080"}
mk = lambda **k: {"views": {v: {"path": f"{B.SB_ROOT}/good/renders/{v}.png", "max": 0.5, "nonblack_fraction": 1.0, "std": 0.1, **k} for v in ("front", "side", "back", "three_quarter")}}
ok_res = {"rc": 0, "lease": {"id": 1}}
out["black_views"] = B.verify_render(ok_res, "", fake, mk(max=0.0, nonblack_fraction=0.0))
out["blank_views"] = B.verify_render(ok_res, "", fake, mk(std=0.0))
out["amd_marker"] = B.verify_render(ok_res, "GPU: AMD Radeon RX (radeonsi)", fake, mk())
out["good_synthetic"] = B.verify_render(ok_res, "ok", fake, mk())
print(json.dumps(out, indent=1))
json.dump(out, open("render_negative_controls.json", "w"), indent=1)
