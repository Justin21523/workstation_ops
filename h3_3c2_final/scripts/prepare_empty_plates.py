#!/usr/bin/python3
"""H3-3c-2 Stage 2B Step 2: Generate & CPU h3-people-qc verify clean uninhabited empty plates for scenes with empty establishing shots, upload, and bind via API."""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

API = "http://127.0.0.1:8000/api/v1"
COMFY_FREE = "http://127.0.0.1:8188/free"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"
IMG_GEN = "/home/justin/.local/bin/img-gen"
PEOPLE_QC = "/mnt/c/ai_tools/agent/h3-people-qc"
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_final")
EVID = BASE_DIR / "evidence"
PLATES_DIR = EVID / "plates"


def api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 120) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} {method} {path}: {exc.read().decode('utf-8', errors='replace')}") from exc


def upload_png(key: str, png_path: Path, notes: str) -> dict[str, Any]:
    boundary = f"----h3plate{uuid.uuid4().hex}"
    fields = {"key": key, "media_type": "IMAGE", "notes": notes}
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{png_path.name}\"\r\nContent-Type: image/png\r\n\r\n".encode("utf-8")
        + png_path.read_bytes()
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        f"{API}/projects/{PROJECT_ID}/references/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with OPENER.open(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def comfy_free() -> None:
    req = urllib.request.Request(
        COMFY_FREE,
        data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with OPENER.open(req, timeout=30) as resp:
            resp.read()
    except Exception as exc:
        print(f"[WARN] ComfyUI /free failed (non-fatal): {exc}", flush=True)


def run_people_qc(path: Path) -> dict[str, Any]:
    out = subprocess.check_output([PEOPLE_QC, str(path)], text=True, env=QC_ENV, timeout=180).strip()
    arr = json.loads(out.splitlines()[-1])
    return arr[0] if isinstance(arr, list) else arr


def generate_clean_plate(scene_id: str, scene: dict[str, Any]) -> dict[str, Any]:
    PLATES_DIR.mkdir(parents=True, exist_ok=True)
    location = str(scene.get("location") or scene_id).strip()
    lighting = str(scene.get("lighting") or "warm cinematic lighting").strip()
    landmarks = str(scene.get("landmarks") or "").strip()
    ambience = str(scene.get("ambience") or "").strip()

    prompt = (
        f"Stylized 3D animated coastal feature film landscape, completely uninhabited {location}, "
        f"{lighting}, {landmarks + ', ' if landmarks else ''}"
        "still calm environment, wide establishing shot, serene architectural scenery, open empty vista."
    )
    attempts = []
    chosen = None
    for idx in range(4):
        seed = 610200 + abs(hash(scene_id)) % 10000 + idx * 17
        name = f"plate_{scene_id}_try{idx}"
        done = subprocess.run(
            [IMG_GEN, "--engine", "qwen-turbo", "--size", "1344x768", "--seed", str(seed), "--name", name, "--out", str(PLATES_DIR), "--prompt", prompt],
            capture_output=True, text=True, check=True, timeout=300,
        )
        png_paths = [Path(ln.strip()) for ln in done.stdout.splitlines() if ln.strip().endswith(".png") and Path(ln.strip()).is_file()]
        if not png_paths:
            raise RuntimeError(f"img-gen returned no PNG path for {scene_id}: {done.stdout}")
        png_path = png_paths[-1]
        qc = run_people_qc(png_path)
        attempts.append({"seed": seed, "png": str(png_path), "people_qc": qc})
        print(f"[PLATE {scene_id}] try={idx} seed={seed} verdict={qc['verdict']} largest={qc['largest_person_height']} clip_label={qc.get('clip_top_label')}", flush=True)
        if qc["verdict"] == "PASS":
            chosen = attempts[-1]
            break
    comfy_free()
    if not chosen:
        raise RuntimeError(f"Failed to generate clean uninhabited plate for {scene_id}: {attempts}")
    return {"prompt": prompt, "chosen": chosen, "attempts": attempts}


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    ingest = json.loads((EVID / "e2e3_live_ingest.json").read_text(encoding="utf-8"))["ingest"]
    clips = ingest["clips"]
    empty_scenes = []
    for c in clips:
        if not (c.get("dialogue_turns") or []) and not (c.get("intentional_vocal_events") or []):
            if c["scene_id"] not in empty_scenes:
                empty_scenes.append(c["scene_id"])

    reg = api("GET", f"/projects/{PROJECT_ID}/prompt-registry")
    scenes_by_id = {s["scene_id"]: s for s in reg["scenes"]}

    # Enhance draft scenes lighting/time_of_day if generic
    SCENE_POLISH = {
        "dawn": ("dawn", "soft rose-gold dawn mist lighting over calm water", "stone harbor pier, wooden skiffs, coiled nets"),
        "afternoon": ("afternoon", "bright golden afternoon coastal sunlight", "weathered stone cliff steps leading to coastal lighthouse"),
        "night": ("night", "warm amber pendant lamp lighting inside wooden farmhouse kitchen at night", "rustic wooden table, stoneware mugs, pendant lamp"),
    }

    results: dict[str, Any] = {"project_id": PROJECT_ID, "license_notice": "Qwen-Image-2.1 non-commercial component (research/acceptance test only)", "scenes": {}}
    for sid, sc in scenes_by_id.items():
        if sid not in {c["scene_id"] for c in clips}:
            continue
        upd_fields = dict(sc)
        low = f"{sid} {sc.get('location','')}".lower()
        for tok, (tod, lit, lmk) in SCENE_POLISH.items():
            if tok in low:
                if not sc.get("time_of_day"):
                    upd_fields["time_of_day"] = tod
                if "Warm balanced natural light" in str(sc.get("lighting") or "") or not sc.get("lighting"):
                    upd_fields["lighting"] = lit
                if not sc.get("landmarks"):
                    upd_fields["landmarks"] = lmk
                break

        plate_info = None
        plate_ref_id = sc.get("empty_plate_reference_id")
        if sid in empty_scenes and not plate_ref_id:
            gen = generate_clean_plate(sid, upd_fields)
            png_path = Path(gen["chosen"]["png"])
            up = upload_png(
                f"empty_plate_{sid}",
                png_path,
                f"H3-3c-2 Stage 2B img-gen qwen-turbo seed={gen['chosen']['seed']} (Qwen-Image-2.1 non-commercial component); CPU h3-people-qc PASS",
            )
            plate_ref_id = up["id"]
            api("POST", f"/projects/{PROJECT_ID}/references/{plate_ref_id}/lock", {})
            plate_info = {**gen, "uploaded_reference": up, "locked": True}

        note = str(upd_fields.get("source_note") or "draft: H3-3c-2 E2E-3")
        if sid in empty_scenes and "Qwen-Image-2.1" not in note:
            note = f"{note} | empty_plate=img-gen:qwen-turbo (Qwen-Image-2.1 non-commercial)"
        saved = api("PUT", f"/projects/{PROJECT_ID}/prompt-registry/scenes/{sid}", {
            "location": upd_fields.get("location") or sid,
            "time_of_day": upd_fields.get("time_of_day") or "",
            "lighting": upd_fields.get("lighting") or "",
            "landmarks": upd_fields.get("landmarks") or "",
            "ambience": upd_fields.get("ambience") or "",
            "people_policy": upd_fields.get("people_policy") or "cast_only",
            "default_blocking": upd_fields.get("default_blocking_json") or {},
            "reference_image_id": upd_fields.get("reference_image_id"),
            "reference_image_enabled": bool(upd_fields.get("reference_image_enabled")),
            "empty_plate_reference_id": plate_ref_id,
            "source_note": note,
        })
        results["scenes"][sid] = {
            "needs_empty_plate": sid in empty_scenes,
            "empty_plate_reference_id": plate_ref_id,
            "plate": plate_info,
            "saved_scene": saved,
        }

    (EVID / "empty_plates.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print("[STEP 2 DONE] empty_scenes=", empty_scenes, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
