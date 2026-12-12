#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 P2-1 Step 4.1: 3-way blind shootout on the 20-target PyQt6 sandbox benchmark.

Compares on identical sandbox screenshots & live clicks (coordinates converted ONLY via coordmap.py):
  Group A: R9700 `iq3s` (:8082) + CPU RapidOCR (0 extra 5080 VRAM)
  Group B: RTX 5080 short-lived Holo2-4B (conditional 1024x1024 zoom-in)
  Group C: RTX 5080 short-lived UI-Venus-2-9B (conditional 1024x1024 zoom-in)
"""
import argparse
import io
import json
import math
import os
import re
import socket
import sys
import time
import urllib.request

sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
sys.path.insert(0, "/mnt/c/ai_tools/gui-grounder")
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools")
import coordmap
from PIL import Image
from sbx import Sbx, JD
from ocr_locate import OCRLocator
from grounder_worker import WORKER_SOCK, locate_with_worker, mem_available_gib, nvidia_vram_mib, sock_rpc
from gui_locate import locate_iq3s_vision, parse_atspi_elements

BENCH_APP = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/bench_app.py"


def pct95(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil(0.95 * len(s)) - 1))
    return round(s[idx], 2)


def find_win_origin(atspi_text: str, targets: list[dict]) -> tuple[float, float]:
    by_label = {t["ocr"]: t for t in targets if t["ocr"]}
    for el in parse_atspi_elements(atspi_text):
        if el["name"] in by_label:
            rx, ry, _, _ = by_label[el["name"]]["rect"]
            return el["x"] - rx, el["y"] - ry
    raise RuntimeError("Could not deduce bench window origin from AT-SPI buttons")


def wait_idle_exit(timeout_s: float = 35.0) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if not os.path.exists(WORKER_SOCK):
            vram, procs = nvidia_vram_mib()
            return {"exited": True, "wait_s": round(time.monotonic() - t0, 1), "vram_mib": vram, "procs": procs}
        time.sleep(0.5)
    return {"exited": False, "wait_s": timeout_s, "vram_mib": nvidia_vram_mib()[0]}


def run_group(group_name: str, mode: str, sb: Sbx, image_path: str, space_line: str, space: coordmap.Space, win_ox: float, win_oy: float, targets: list[dict], gt_path: str, ocr_engine: OCRLocator | None) -> dict:
    vram_base, _ = nvidia_vram_mib()
    peak_vram = vram_base
    min_mem = mem_available_gib()
    cold_start_s = 0.0
    per_target = []
    latencies = []
    errors_px = []

    print(f"\n=== Running {group_name} ({mode}) across {len(targets)} targets ===", flush=True)
    for idx, t in enumerate(targets, 1):
        clicks_before = len(json.load(open(gt_path))["clicks"])
        t0 = time.perf_counter()
        res = None
        sub_source = mode

        if mode == "iq3s_ocr":
            if t["ocr"] and ocr_engine is not None:
                o = ocr_engine.locate(image_path, t["ocr"], space=space)
                if o.get("found") and o.get("best"):
                    b = o["best"]
                    res = {
                        "ok": True, "used_zoom": False,
                        "logical_x": b["logical_x"], "logical_y": b["logical_y"],
                        "click_x": b["click_x"], "click_y": b["click_y"],
                    }
                    sub_source = "rapidocr_cpu"
            if res is None:
                res = locate_iq3s_vision(image_path, t["desc"], space, zoom_mode="conditional")
                sub_source = "iq3s_8082"
        else:
            res = locate_with_worker(mode, image_path, t["desc"], space_line=space_line, zoom="conditional", idle_s=25.0)
            if res.get("cold_start") and res.get("cold_start_s"):
                cold_start_s = float(res["cold_start_s"])
            sub_source = mode

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        vnow, _ = nvidia_vram_mib()
        mnow = mem_available_gib()
        peak_vram = max(peak_vram, vnow, int(res.get("peak_vram_mib") or 0))
        min_mem = min(min_mem, mnow)

        hit = False
        err_px = None
        cx = cy = None
        if res.get("ok") and "click_x" in res and "click_y" in res:
            cx, cy = int(res["click_x"]), int(res["click_y"])
            _, _, call_err = sb.call("mouse_click", x=cx, y=cy)
            time.sleep(0.15)
            clicks_now = json.load(open(gt_path))["clicks"]
            if len(clicks_now) > clicks_before:
                rec = clicks_now[-1]
                hit = (rec["hit_id"] == t["id"])
                err_px = round(math.hypot(rec["lx"] - t["cx"], rec["ly"] - t["cy"]), 2)
            else:
                # Clicked outside window boundary
                err_px = round(math.hypot((cx - win_ox) - t["cx"], (cy - win_oy) - t["cy"]), 2)
        else:
            err_px = 999.0

        latencies.append(dt_ms)
        errors_px.append(err_px)
        row = {
            "id": t["id"], "cat": t["cat"], "source": sub_source,
            "ok": bool(res.get("ok")), "hit": hit,
            "used_zoom": bool(res.get("used_zoom")),
            "click": [cx, cy], "err_px": err_px, "ms": dt_ms,
        }
        per_target.append(row)
        print(f"  [{idx:02d}/20] {t['id']:15s} ({t['cat']:11s}) src={sub_source:13s} hit={str(hit):5s} err={err_px:6.2f}px zoom={str(row['used_zoom']):5s} ms={dt_ms}", flush=True)

    # For GPU models, check 25s idle watchdog return if active
    idle_check = None
    if mode != "iq3s_ocr":
        idle_check = wait_idle_exit(timeout_s=33.0)
        print(f"  [WATCHDOG] {group_name} idle exit: {idle_check}", flush=True)

    by_cat = {}
    for cat in ("std_button", "blind_icon", "mini_target"):
        sub = [r for r in per_target if r["cat"] == cat]
        by_cat[cat] = f"{sum(1 for r in sub if r['hit'])}/{len(sub)}"

    hits_total = sum(1 for r in per_target if r["hit"])
    return {
        "group": group_name,
        "mode": mode,
        "hits": hits_total,
        "total": len(targets),
        "hit_rate_pct": round(100.0 * hits_total / len(targets), 1),
        "hits_by_cat": by_cat,
        "mean_err_px": round(sum(errors_px) / len(errors_px), 2),
        "p95_err_px": pct95(errors_px),
        "mean_ms": round(sum(latencies) / len(latencies), 2),
        "p95_ms": pct95(latencies),
        "cold_start_s": cold_start_s,
        "vram_baseline_mib": vram_base,
        "vram_peak_mib": peak_vram,
        "vram_delta_peak_mib": peak_vram - vram_base,
        "min_mem_available_gib": round(min_mem, 2),
        "idle_watchdog": idle_check,
        "per_target": per_target,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/shootout_results.json")
    ap.add_argument("--groups", default="all", help="comma list of A,B,C or all")
    ap.add_argument("--merge-from", default="", help="merge previously saved group results from JSON")
    a = ap.parse_args()
    want = {"A", "B", "C"} if a.groups.lower() == "all" else {x.strip().upper() for x in a.groups.split(",") if x.strip()}

    out_rel = "/work/tool_out/desktop-d2test-main/p21_shootout_gt.json"
    out_host = f"{JD}/p21_shootout_gt.json"
    if os.path.exists(out_host):
        os.remove(out_host)

    ocr_engine = OCRLocator() if "A" in want else None
    sb = Sbx(timeout=1800)
    try:
        t, _, e = sb.call("session_start")
        assert not e, t
        t, _, e = sb.call("launch_app", command=f"python3 {BENCH_APP} {out_rel}")
        assert not e, t
        time.sleep(3.5)

        t_scr, imgs, e = sb.call("screenshot")
        assert not e and imgs, t_scr
        space_line = next((ln for ln in t_scr.splitlines() if "Coordinate space:" in ln), t_scr)
        shot_path = "/tmp/p21_shootout_screen.png"
        im = Image.open(io.BytesIO(imgs[0])).convert("RGB")
        im.save(shot_path)
        sp = coordmap.parse_space_line(space_line, im.size[0], im.size[1])
        assert sp is not None, f"failed to parse space_line from: {t_scr}"

        t_tree, _, e = sb.call("accessibility_tree", max_depth=4)
        assert not e, t_tree
        gt = json.load(open(out_host))
        win_ox, win_oy = find_win_origin(t_tree, gt["targets"])

        existing = {}
        if a.merge_from and os.path.isfile(a.merge_from):
            for g in json.load(open(a.merge_from)).get("groups", []):
                existing[g["mode"]] = g

        groups = []
        if "A" in want:
            groups.append(run_group("Group_A_iq3s_RapidOCR", "iq3s_ocr", sb, shot_path, space_line, sp, win_ox, win_oy, gt["targets"], out_host, ocr_engine))
        elif "iq3s_ocr" in existing:
            groups.append(existing["iq3s_ocr"])

        if "B" in want:
            groups.append(run_group("Group_B_Holo2_4B", "holo2-4b", sb, shot_path, space_line, sp, win_ox, win_oy, gt["targets"], out_host, None))
        elif "holo2-4b" in existing:
            groups.append(existing["holo2-4b"])

        if "C" in want:
            groups.append(run_group("Group_C_UI_Venus_2_9B", "ui-venus-2-9b", sb, shot_path, space_line, sp, win_ox, win_oy, gt["targets"], out_host, None))
        elif "ui-venus-2-9b" in existing:
            groups.append(existing["ui-venus-2-9b"])

        summary = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "screen_img_size": list(im.size),
            "space_line": space_line,
            "window_origin": [win_ox, win_oy],
            "groups": groups,
        }
        gpu_groups = [g for g in groups if g["mode"] != "iq3s_ocr"]
        if gpu_groups:
            winner = max(gpu_groups, key=lambda g: (g["hits"], -g["mean_err_px"], -g["mean_ms"]))
            summary["winner_model"] = winner["mode"]
            summary["winner_group"] = winner["group"]
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print("\n=== SHOOTOUT SUMMARY ===")
        for g in summary["groups"]:
            print(f"  {g['group']:24s}: {g['hits']}/20 ({g['hit_rate_pct']}%) cats={g['hits_by_cat']} mean_err={g['mean_err_px']}px mean={g['mean_ms']}ms p95={g['p95_ms']}ms cold={g['cold_start_s']}s vram_peak={g['vram_peak_mib']}MiB min_ram={g['min_mem_available_gib']}GiB")
        if summary.get("winner_model"):
            print(f"WINNER: {summary['winner_model']}")
    finally:
        try:
            sb.p.kill()
            sb.p.wait(5)
        except Exception:
            pass
        sb.close()
        try:
            os.remove("/tmp/p21_shootout_screen.png")
        except OSError:
            pass


if __name__ == "__main__":
    main()
