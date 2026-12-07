#!/usr/bin/python3
"""H3-3b5 Step 4 (B2): Empty-scene comparison Q1 (H3 FL2VA T2V) vs Q2 (H3 FL2VA I2V) vs Q3 (LTX-2.5 I2V).

Switches model families cleanly with ComfyUI POST /free, checks MemAvailable >= 20 GiB & OOM == 0,
records every render in evidence/render_budget.json (cap=100), runs CPU h3-people-qc on all 12 videos,
and evaluates Q3 audio loudness/presence.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3b5")
EVID = BASE_DIR / "evidence"
VIDEOS = BASE_DIR / "videos"
SHEETS = BASE_DIR / "sheets"
BUDGET_FILE = EVID / "render_budget.json"
PLATE_SRC = BASE_DIR / "scene_ref/plate_h3_3b5_qwen-turbo_53005.png"
COMFY_IN = Path("/mnt/c/ai_tools/comfyui/input")
COMFY_OUT = Path("/mnt/c/ai_tools/comfyui/output")
COMFY_URL = "http://127.0.0.1:8188"
SEEDS = (99101, 99102, 99103, 99104)
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# Prompts following official base-en.txt 3-section spec; strictly empty harbor, zero people/clothing/hair cues
Q1_T2V_PROMPT = (
    "integrated_multimodal_description:\n"
    "[0s-5.2s] Wide establishing shot of an empty Italian coastal harbor quay bathed in warm golden afternoon sunlight, "
    "in a stylized 3D animated feature film look with soft global illumination, appealing rounded shapes, and rich warm colors. "
    "An empty cobblestone quay bordered by weathered stone bollards and warm pastel waterfront buildings stretches along turquoise water. "
    "Several small wooden fishing boats sit gently moored in the calm cove as soft ripples shimmer on the surface and warm sunbeams cross the stone steps. "
    "The camera holds completely steady on the uninhabited, peaceful waterfront from start to finish.\n\n"
    "overall_soundscape:\n"
    "Gentle harbor water laps softly against the stone wall and wooden hulls, accompanied by a calm coastal breeze and faint distant gull calls in open air.\n\n"
    "non_diegetic_music:\n"
    "None"
)

Q2_I2V_PROMPT = (
    "integrated_multimodal_description:\n"
    "Opening cleanly from the initial sunlit harbor frame and continuing uninterrupted for 5.2 seconds in the same stylized 3D animated feature film look: "
    "[0s-2.5s] The camera holds steady in a wide establishing frame across the empty stone quay and pastel waterfront buildings while gentle turquoise ripples shimmer across the cove and moored wooden boats sway lightly on calm swells. "
    "[2.5s-5.2s] Warm golden afternoon sunlight glints off the water beside the stone steps, shutters and harbor banners stir faintly in a soft sea breeze, and tiny sun-dappled wavelets lap against the quay wall while every walkway remains quiet and uninhabited.\n\n"
    "overall_soundscape:\n"
    "Soft Mediterranean harbor water laps rhythmically against stone and timber, mixed with a quiet coastal breeze and a faint far-off gull cry over open water.\n\n"
    "non_diegetic_music:\n"
    "None"
)

Q3_LTX_PROMPT = (
    "Continuing smoothly from the initial sunlit stylized 3D animated Italian harbor frame: the camera holds steady on a wide view "
    "of the peaceful empty cobblestone quay, pastel buildings, and turquoise cove. Gentle ripples shimmer across the clear harbor water "
    "and small moored wooden boats bob subtly in the calm breeze under warm golden afternoon sunlight. Quiet harbor water laps against "
    "the stone wall with soft coastal air and faint distant gull ambience."
)


def check_headroom(min_gib: float = 20.0) -> dict[str, Any]:
    kb = 0
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith("MemAvailable:"):
            kb = int(ln.split()[1])
            break
    avail = round(kb / (1024 * 1024), 2)
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom = sum(1 for l in dmesg.stdout.splitlines() if "Out of memory" in l)
    if avail < min_gib:
        raise RuntimeError(f"MemAvailable {avail} GiB < {min_gib} GiB")
    if oom > 0:
        raise RuntimeError(f"OOM detected in dmesg: {oom}")
    return {"mem_available_gib": avail, "oom_count": oom}


def free_comfyui() -> None:
    req = urllib.request.Request(
        f"{COMFY_URL}/free",
        data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with OPENER.open(req, timeout=30) as r:
        r.read()
    time.sleep(3)


def reserve_budget(phase: str, case_key: str, seed: int) -> int:
    b = json.loads(BUDGET_FILE.read_text()) if BUDGET_FILE.exists() else {"cap": 100, "used": 0, "events": []}
    if int(b["used"]) + 1 > int(b["cap"]):
        raise RuntimeError(f"Render cap reached ({b['used']}/{b['cap']})")
    b["used"] = int(b["used"]) + 1
    b["events"].append({"n": b["used"], "phase": phase, "case": case_key, "seed": seed, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    tmp = str(BUDGET_FILE) + ".tmp"
    Path(tmp).write_text(json.dumps(b, indent=1))
    os.replace(tmp, BUDGET_FILE)
    return int(b["used"])


def h3_fl2va_graph(prompt: str, seed: int, prefix: str, *, plate_filename: str | None = None) -> dict[str, Any]:
    i2v_inputs: dict[str, Any] = {
        "clip": ["128", 0],
        "vae": ["119", 0],
        "prompt": ["138", 0],
        "width": 736,
        "height": 416,
        "length": 124,
    }
    graph: dict[str, Any] = {
        "119": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
        "120": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "127": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
        "128": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "type": "minimax", "device": "default"}},
        "138": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": prompt}},
        "136": {"class_type": "MiniMaxH3ImageToVideo", "inputs": i2v_inputs},
        "123": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "124": {"class_type": "BasicScheduler", "inputs": {"model": ["127", 0], "scheduler": "simple", "steps": 20, "denoise": 1}},
        "126": {"class_type": "BasicGuider", "inputs": {"model": ["127", 0], "conditioning": ["136", 0]}},
        "129": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "125": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["129", 0], "guider": ["126", 0], "sampler": ["123", 0], "sigmas": ["124", 0], "latent_image": ["136", 1]
        }},
        "121": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["125", 0], "vae": ["120", 0]}},
        "122": {"class_type": "VAEDecode", "inputs": {"samples": ["125", 0], "vae": ["119", 0]}},
        "130": {"class_type": "CreateVideo", "inputs": {"images": ["122", 0], "audio": ["121", 0], "fps": 24, "bit_depth": 8, "color_space": "sRGB"}},
        "92": {"class_type": "SaveVideo", "inputs": {"video": ["130", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }
    if plate_filename is not None:
        graph["169"] = {"class_type": "LoadImage", "inputs": {"image": plate_filename}}
        i2v_inputs["first_frame"] = ["169", 0]
    return graph


def submit_comfy(graph: dict[str, Any], out_copy: Path) -> tuple[Path, float]:
    t0 = time.time()
    req = urllib.request.Request(
        f"{COMFY_URL}/prompt",
        data=json.dumps({"prompt": graph}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with OPENER.open(req, timeout=60) as r:
        pid = json.load(r)["prompt_id"]
    while True:
        time.sleep(3)
        with OPENER.open(f"{COMFY_URL}/history/{pid}", timeout=30) as r:
            hist = json.load(r)
        if pid not in hist:
            continue
        item = hist[pid]
        status = (item.get("status") or {}).get("status_str")
        if status == "error":
            raise RuntimeError(f"ComfyUI failed for {pid}: {item.get('status')}")
        if (item.get("status") or {}).get("completed"):
            outs = item.get("outputs") or {}
            node92 = outs.get("92") or {}
            files = node92.get("images") or node92.get("videos") or node92.get("gifs") or []
            if not files:
                raise RuntimeError(f"No SaveVideo output for {pid}: {outs}")
            f0 = files[0]
            src = COMFY_OUT / (f0.get("subfolder") or "") / f0["filename"]
            out_copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out_copy)
            return out_copy, round(time.time() - t0, 2)


def audio_stats(video: Path) -> dict[str, Any]:
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)
    ], text=True))
    a = next((s for s in probe.get("streams", []) if s.get("codec_type") == "audio"), None)
    eb = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(video), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                        capture_output=True, text=True, check=False).stderr
    lufs = None
    for ln in eb.splitlines():
        if "I:" in ln and "LUFS" in ln:
            try:
                lufs = float(ln.split("I:")[1].split("LUFS")[0].strip())
            except Exception:
                pass
    return {"has_audio": a is not None, "sample_rate": a.get("sample_rate") if a else None,
            "channels": a.get("channels") if a else None, "integrated_lufs": lufs}


def score_people(video: Path) -> dict[str, Any]:
    out = subprocess.check_output(["/mnt/c/ai_tools/agent/h3-people-qc", str(video)], text=True, env=QC_ENV, timeout=600)
    return json.loads(out)[0]


def make_sheet(records: list[dict[str, Any]], out_path: Path) -> None:
    cols, rows_n = 4, 3
    w, h = 480, 300
    canvas = Image.new("RGB", (w * cols, h * rows_n + 44), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    draw.text((14, 12), "H3-3b5 Step 4 (B2): Q1 H3-FL2VA-T2V | Q2 H3-FL2VA-I2V (53005) | Q3 LTX-2.5-I2V (53005)", fill=(240, 240, 245), font=font)
    for idx, rec in enumerate(records):
        c, r = idx % cols, idx // cols
        x0, y0 = c * w, 44 + r * h
        vid = rec["video"]
        png = f"/tmp/b2_mid_{idx}.png"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "2.5", "-i", vid, "-vframes", "1", png], check=True)
        im = Image.open(png).convert("RGB").resize((w - 16, 250))
        canvas.paste(im, (x0 + 8, y0 + 42))
        qc = rec["people_qc"]
        tag = f"{rec['group']} s={rec['seed']} -> {qc['verdict']} ({rec['wall_sec']}s)"
        sub = f"coco={qc['largest_person_height']:.3f} clip={qc.get('clip_pos_prob', 0):.3f} diff={qc.get('clip_diff', 0):+.3f} lufs={rec['audio']['integrated_lufs']}"
        color = (120, 240, 150) if qc["verdict"] == "PASS" else (255, 130, 130)
        draw.text((x0 + 10, y0 + 6), tag, fill=color, font=font)
        draw.text((x0 + 10, y0 + 22), sub, fill=(210, 215, 225), font=font)
        Path(png).unlink(missing_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, quality=92)


def main() -> None:
    EVID.mkdir(parents=True, exist_ok=True)
    VIDEOS.mkdir(parents=True, exist_ok=True)
    state_file = EVID / "state_b2_showdown.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}

    # Stage 53005 plate into ComfyUI input
    COMFY_IN.mkdir(parents=True, exist_ok=True)
    plate_name = "h3_3b5_plate_53005.png"
    shutil.copy2(PLATE_SRC, COMFY_IN / plate_name)

    # Check headroom & clear ComfyUI before H3 FL2VA runs
    print("Freeing ComfyUI before H3 FL2VA Q1/Q2...", flush=True)
    free_comfyui()
    print("Headroom before Q1/Q2:", check_headroom(), flush=True)

    # Q1: H3 FL2VA T2V + Q2: H3 FL2VA I2V (same model family, run back-to-back cleanly)
    for group, prompt, pfile in [
        ("Q1_h3_t2v", Q1_T2V_PROMPT, None),
        ("Q2_h3_i2v", Q2_I2V_PROMPT, plate_name),
    ]:
        for seed in SEEDS:
            ckey = f"{group}_{seed}"
            if state.get(ckey, {}).get("done"):
                continue
            reserve_budget("b2", ckey, seed)
            out_mp4 = VIDEOS / f"{ckey}.mp4"
            graph = h3_fl2va_graph(prompt, seed, f"h3_3b5/b2/{ckey}", plate_filename=pfile)
            vid, sec = submit_comfy(graph, out_mp4)
            qc = score_people(vid)
            aud = audio_stats(vid)
            rec = {"done": True, "group": group, "seed": seed, "video": str(vid), "wall_sec": sec, "people_qc": qc, "audio": aud}
            state[ckey] = rec
            state_file.write_text(json.dumps(state, indent=1))
            print(ckey, qc["verdict"], f"sec={sec}", aud, flush=True)

    # Free ComfyUI & verify MemAvailable + OOM before switching model family to LTX-2.5
    print("Freeing ComfyUI before switching model family to LTX-2.5...", flush=True)
    free_comfyui()
    print("Headroom before Q3 (LTX-2.5):", check_headroom(), flush=True)

    ltx_out_dir = BASE_DIR / "ltx_out"
    ltx_out_dir.mkdir(parents=True, exist_ok=True)
    for seed in SEEDS:
        ckey = f"Q3_ltx_i2v_{seed}"
        if state.get(ckey, {}).get("done"):
            continue
        reserve_budget("b2", ckey, seed)
        t0 = time.time()
        cmd = [
            "/home/justin/.local/bin/ltx-preview",
            "--image", str(PLATE_SRC),
            "--prompt", Q3_LTX_PROMPT,
            "--sec", "5",
            "--size", "1024x576",
            "--seed", str(seed),
            "--out", str(ltx_out_dir),
            "--name", f"Q3_ltx_i2v",
        ]
        done = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=600)
        mp4 = Path(done.stdout.strip().splitlines()[-1])
        sec = round(time.time() - t0, 2)
        dst = VIDEOS / f"{ckey}.mp4"
        shutil.copy2(mp4, dst)
        qc = score_people(dst)
        aud = audio_stats(dst)
        meta_json = mp4.with_suffix(".json")
        meta = json.loads(meta_json.read_text()) if meta_json.is_file() else {}
        rec = {"done": True, "group": "Q3_ltx_i2v", "seed": seed, "video": str(dst), "wall_sec": sec, "people_qc": qc, "audio": aud, "ltx_meta": meta}
        state[ckey] = rec
        state_file.write_text(json.dumps(state, indent=1))
        print(ckey, qc["verdict"], f"sec={sec}", aud, flush=True)

    # Free ComfyUI after LTX-2.5 so H3 starts clean later
    free_comfyui()
    print("Headroom after Q3:", check_headroom(), flush=True)

    # Summarize & build contact sheet
    ordered = [state[f"{g}_{s}"] for g in ("Q1_h3_t2v", "Q2_h3_i2v", "Q3_ltx_i2v") for s in SEEDS]
    make_sheet(ordered, SHEETS / "b2_empty_showdown.jpg")

    summary: dict[str, Any] = {}
    for g in ("Q1_h3_t2v", "Q2_h3_i2v", "Q3_ltx_i2v"):
        items = [state[f"{g}_{s}"] for s in SEEDS]
        passes = sum(1 for x in items if x["people_qc"]["verdict"] == "PASS")
        warns = sum(1 for x in items if x["people_qc"]["verdict"] == "WARN")
        fails = sum(1 for x in items if x["people_qc"]["verdict"] == "FAIL")
        avg_sec = round(sum(x["wall_sec"] for x in items) / len(items), 2)
        summary[g] = {"pass": passes, "warn": warns, "fail": fails, "avg_wall_sec": avg_sec,
                      "avg_clip_diff": round(sum(x["people_qc"].get("clip_person_diff", 0.0) for x in items) / len(items), 4)}
    out_summary = {"summary": summary, "headroom_end": check_headroom(), "cases": state}
    (EVID / "b2_comparison.json").write_text(json.dumps(out_summary, indent=1))
    print("SUMMARY:", json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
