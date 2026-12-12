#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 Phase D: Full Automated Clean-Room Regression Suite (Steps 1.1 - 1.7)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw

AI_ENV_PY = "/home/justin/miniconda3/envs/ai_env/bin/python"
AI_ENV_PYTEST = "/home/justin/miniconda3/envs/ai_env/bin/pytest"
GROUNDER_PY = "/mnt/c/ai_tools/gui-grounder/venv/bin/python"


def run_cmd(cmd: list[str], cwd: str | None = None, env_extra: dict | None = None, timeout: int = 120) -> dict:
    t0 = time.perf_counter()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BASH_FUNC_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return {
        "rc": r.returncode,
        "duration_s": round(time.perf_counter() - t0, 2),
        "stdout": r.stdout.strip(),
        "stderr": r.stderr.strip(),
    }


def check_1_sidecar_pytest() -> dict:
    res = run_cmd([AI_ENV_PYTEST, "-q", "-p", "no:cacheprovider", "/mnt/c/ai_tools/ai-llm/sidecar/tests/"])
    passed_ok = res["rc"] == 0 and "passed" in res["stdout"]
    return {"name": "1_sidecar_pytest", "passed": passed_ok, "duration_s": res["duration_s"], "summary": res["stdout"].splitlines()[-1] if res["stdout"] else res["stderr"]}


def check_2_coordmap_rapidocr_cpu() -> dict:
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as td:
        img_p = os.path.join(td, "ocr_smoke.png")
        im = Image.new("RGB", (640, 360), (24, 28, 36))
        dr = ImageDraw.Draw(im)
        dr.rectangle([180, 140, 460, 210], fill=(37, 99, 235), outline=(255, 255, 255), width=2)
        dr.text((220, 168), "DEPLOY_OK", fill=(255, 255, 255))
        im.save(img_p)

        code = f'''import json, os, sys
os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
sys.path.insert(0, "/mnt/c/ai_tools/gui-grounder")
import coordmap
from ocr_locate import OCRLocator
loc = OCRLocator()
sp = coordmap.Space(0.0, 0.0, 640.0, 360.0, 640, 360)
r = loc.locate({img_p!r}, "DEPLOY_OK", space=sp)
print(json.dumps({{"found": r.get("found"), "best": r.get("best"), "cuda_env": os.environ.get("CUDA_VISIBLE_DEVICES")}}))
'''
        res = run_cmd([GROUNDER_PY, "-B", "-c", code], env_extra={"CUDA_VISIBLE_DEVICES": ""})
        data = json.loads(res["stdout"].splitlines()[-1]) if res["rc"] == 0 else {}
        best = data.get("best") or {}
        in_box = bool(data.get("found") and 180 <= best.get("click_x", -1) <= 460 and 140 <= best.get("click_y", -1) <= 210)
        return {
            "name": "2_coordmap_rapidocr_cpu",
            "passed": bool(res["rc"] == 0 and in_box and data.get("cuda_env") == ""),
            "duration_s": round(time.perf_counter() - t0, 2),
            "details": data,
        }


def check_3_app_adapters_registry_and_discord() -> dict:
    t0 = time.perf_counter()
    reg_p = "/mnt/c/ai_tools/app-adapters/registry.json"
    reg = json.load(open(reg_p, encoding="utf-8"))
    adapters = reg.get("adapters") or {}
    sys.path.insert(0, "/mnt/c/ai_tools/app-adapters")
    missing_or_bad = []
    for k, meta in adapters.items():
        mod_name = meta.get("module")
        fn_name = meta.get("verify_fn")
        mod_file = f"/mnt/c/ai_tools/app-adapters/{mod_name}.py"
        if not os.path.isfile(mod_file):
            missing_or_bad.append(f"{k}:missing_file")
            continue
        spec = importlib.util.spec_from_file_location(mod_name, mod_file)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        if not callable(getattr(m, fn_name, None)):
            missing_or_bad.append(f"{k}:missing_fn_{fn_name}")

    from discord_formatter import paginate_discord_message, chunk_embed_fields, SAFE_ALLOWED_MENTIONS
    long_txt = "Intro @everyone\n```python\n" + "\n".join(f"x_{i:03d} = 'workstation_phase_d_check_{i:03d}'" for i in range(130)) + "\n```\nEnd."
    pages = paginate_discord_message(long_txt, max_len=1900)
    fields = chunk_embed_fields([{"name": "Big", "value": "A" * 1500}], max_field_val=1024)
    fmt_ok = (
        len(pages) >= 2
        and all(len(p["content"]) <= 1900 and p["allowed_mentions"] == SAFE_ALLOWED_MENTIONS for p in pages)
        and all(len(f["value"]) <= 1024 for f in fields)
    )
    return {
        "name": "3_app_adapters_registry_and_discord",
        "passed": (len(adapters) == 11 and not missing_or_bad and fmt_ok),
        "duration_s": round(time.perf_counter() - t0, 2),
        "adapters_count": len(adapters),
        "missing_or_bad": missing_or_bad,
        "discord_pages": len(pages),
        "fmt_ok": fmt_ok,
    }


def check_4_long_task() -> dict:
    res = run_cmd([GROUNDER_PY, "-B", "/mnt/c/ai_tools/long-task/test_long_task.py"])
    return {"name": "4_long_task_tests", "passed": res["rc"] == 0, "duration_s": res["duration_s"], "tail": res["stderr"].splitlines()[-3:] if res["stderr"] else []}


def check_5_security_layers() -> dict:
    res = run_cmd([GROUNDER_PY, "-B", "/mnt/c/ai_tools/security-layers/test_security_layers.py"])
    return {"name": "5_security_layers_tests_qllm", "passed": res["rc"] == 0, "duration_s": res["duration_s"], "tail": res["stderr"].splitlines()[-3:] if res["stderr"] else []}


def check_6_remote_agent() -> dict:
    res = run_cmd([GROUNDER_PY, "-B", "/mnt/c/ai_tools/remote-agent/test_remote_agent.py"])
    return {"name": "6_remote_agent_tests_w2", "passed": res["rc"] == 0, "duration_s": res["duration_s"], "tail": res["stderr"].splitlines()[-3:] if res["stderr"] else []}


def check_7_p15b_graders() -> dict:
    t0 = time.perf_counter()
    graders = [
        "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15b/graders/bench1_async_pipeline/grade_bench1.py",
        "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15b/graders/bench2_3d_physics/grade_bench2.py",
        "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15b/graders/bench3_refactor_perf/grade_bench3.py",
    ]
    subs = []
    all_ok = True
    for g in graders:
        r = run_cmd([AI_ENV_PY, "-B", g, "--selftest"])
        ok = r["rc"] == 0
        all_ok = all_ok and ok
        subs.append({"grader": os.path.basename(g), "passed": ok, "duration_s": r["duration_s"]})
    return {"name": "7_p15b_graders_selftest", "passed": all_ok, "duration_s": round(time.perf_counter() - t0, 2), "subs": subs}


def main():
    t0 = time.perf_counter()
    checks = [
        check_1_sidecar_pytest(),
        check_2_coordmap_rapidocr_cpu(),
        check_3_app_adapters_registry_and_discord(),
        check_4_long_task(),
        check_5_security_layers(),
        check_6_remote_agent(),
        check_7_p15b_graders(),
    ]
    out = {
        "passed": all(c["passed"] for c in checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "total_duration_s": round(time.perf_counter() - t0, 2),
        "checks": checks,
    }
    p = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/phase_d/regression_results.json"
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["passed"] else 1)


if __name__ == "__main__":
    main()
