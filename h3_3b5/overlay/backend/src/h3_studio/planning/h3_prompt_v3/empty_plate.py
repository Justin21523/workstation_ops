"""Resolve or auto-generate verified empty-scene first-frame plate references for r5-v3."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Project, PromptScene, Reference
from h3_studio.domain.enums import ReferenceMediaType
from h3_studio.planning.h3_prompt_v3.compiler import V31Error

IMG_GEN_BIN = "/home/justin/.local/bin/img-gen"
PEOPLE_QC_BIN = "/mnt/c/ai_tools/agent/h3-people-qc"
DEFAULT_PLATE_SEEDS = (53005, 53006, 53007)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_plate_prompt(project: Project, scene: PromptScene) -> str:
    visual = str(((project.settings_json or {}).get("visual_style") or {}).get("text") or "").strip()
    parts = [p.strip().rstrip(".") for p in (visual, scene.location, scene.time_of_day, scene.lighting, scene.landmarks) if p and p.strip()]
    parts.append("Wide establishing landscape view, calm uninhabited scenery, crisp architecture, sky and light")
    return ". ".join(parts) + "."


def ensure_empty_plate_reference(
    session: Session,
    project: Project,
    scene: PromptScene,
    *,
    settings: AppSettings | None = None,
) -> Reference:
    """Return the scene's verified empty_plate Reference, generating one via img-gen if missing."""
    if scene.empty_plate_reference_id is not None:
        existing = session.get(Reference, scene.empty_plate_reference_id)
        if existing is not None and existing.project_id == project.id:
            return existing
        raise V31Error("EMPTY_PLATE_REFERENCE_MISSING", f"scene={scene.scene_id!r}")

    key = f"empty-plate-{scene.scene_id}"
    prior = session.scalar(
        select(Reference).where(Reference.project_id == project.id, Reference.key == key, Reference.is_active.is_(True))
        .order_by(Reference.version.desc()).limit(1)
    )
    if prior is not None:
        scene.empty_plate_reference_id = prior.id
        session.flush()
        return prior

    prompt = _build_plate_prompt(project, scene)
    qc_env = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
    chosen: Path | None = None
    chosen_seed: int | None = None
    with tempfile.TemporaryDirectory(prefix="h3_empty_plate_") as tmp:
        for seed in DEFAULT_PLATE_SEEDS:
            done_gen = subprocess.run(
                [IMG_GEN_BIN, "--model", "qwen-turbo", "--prompt", prompt, "--size", "1344x768",
                 "--seed", str(seed), "--out", tmp, "--name", f"plate_{scene.scene_id}"],
                capture_output=True, text=True, check=False, timeout=300,
            )
            if done_gen.returncode != 0:
                continue
            out_img = Path(done_gen.stdout.strip().splitlines()[-1])
            if not out_img.is_file():
                continue
            done_qc = subprocess.run(
                [PEOPLE_QC_BIN, str(out_img)],
                capture_output=True, text=True, check=False, timeout=180, env=qc_env,
            )
            if done_qc.returncode != 0:
                continue
            qc_res = json.loads(done_qc.stdout)[0]
            if qc_res.get("verdict") == "PASS":
                chosen = out_img
                chosen_seed = seed
                break

        if chosen is None:
            raise V31Error("EMPTY_PLATE_GENERATION_FAILED", f"scene={scene.scene_id!r} produced no clean plate")

        ref_root = (settings.resolved_project_root if settings else Path.cwd()) / "references" / "empty_plates"
        ref_root.mkdir(parents=True, exist_ok=True)
        dest = ref_root / f"{scene.scene_id}_{chosen_seed}_{uuid.uuid4().hex[:8]}.png"
        shutil.copy2(chosen, dest)

    digest = _sha256_file(dest)
    rel = str(dest)
    if settings is not None and dest.is_relative_to(settings.resolved_project_root):
        rel = str(dest.relative_to(settings.resolved_project_root))

    ref = Reference(
        project_id=project.id,
        key=key,
        media_type=ReferenceMediaType.IMAGE,
        source_uri=f"img-gen:qwen-turbo:{chosen_seed}",
        managed_path=rel,
        version=1,
        checksum=digest,
        is_active=True,
        is_locked=True,
        tags_json=["empty_plate", scene.scene_id],
        notes=f"Auto-generated empty plate (seed={chosen_seed})",
    )
    session.add(ref)
    session.flush()
    scene.empty_plate_reference_id = ref.id
    session.flush()
    return ref
