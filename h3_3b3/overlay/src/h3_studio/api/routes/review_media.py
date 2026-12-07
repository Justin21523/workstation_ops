from __future__ import annotations

import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings, resolve_project_storage_root
from h3_studio.db.models import Candidate

router = APIRouter(
    prefix="/review/candidates",
    tags=["review"],
)

VideoVariant = Literal["rendered", "canonical", "raw"]
EvidenceKind = Literal[
    "first_frame",
    "last_frame",
    "frame_000",
    "frame_025",
    "frame_050",
    "frame_075",
    "frame_100",
]


def _session_factory(
    request: Request,
) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory

    return factory


def _resolve_video_path(
    *,
    raw_path: str | None,
    root: Path,
    variant: VideoVariant,
) -> Path:
    normalized = (raw_path or "").strip()

    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{variant} video does not exist",
        )

    resolved_root = root.expanduser().resolve()

    candidate_path = Path(normalized).expanduser()

    if not candidate_path.is_absolute():
        candidate_path = resolved_root / candidate_path

    resolved_path = candidate_path.resolve()

    if not resolved_path.is_relative_to(resolved_root):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"{variant} video artifact is outside the configured media root"),
        )

    if not resolved_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{variant} video file is missing",
        )

    return resolved_path


@router.get("/{candidate_id}/video")
def get_candidate_video(
    candidate_id: uuid.UUID,
    request: Request,
    variant: VideoVariant = "rendered",
) -> FileResponse:
    factory = _session_factory(request)

    settings: AppSettings = request.app.state.settings

    with factory() as session:
        candidate = session.get(
            Candidate,
            candidate_id,
        )

        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )

        if variant == "raw":
            # Explicit, intentional access to the unmodified raw H3
            # artifact -- forensic/QC use only, never the default review
            # path.
            video_path = _resolve_video_path(
                raw_path=candidate.video_path,
                root=(settings.resolved_comfyui_output_root),
                variant=variant,
            )
        elif variant == "rendered":
            # LF2-R4T-F15-G-P2.2 Part C: this is the actual human-review
            # playback path. Real H3 raw audio can contain unauthorized
            # speech even for a strict NO_DIALOGUE Candidate (see
            # docs/LF2-R4T-F15-G-V1-V8-REVIEW-PACKAGE.md) -- serving
            # candidate.video_path unconditionally meant a reviewer would
            # hear raw H3 audio even when a product-safe DELIVERY_VIDEO
            # artifact (production/delivery_pipeline.py) already exists
            # for this exact Candidate. Prefer the delivery artifact when
            # one exists; fall back to raw only for Candidates the
            # delivery policy was never applicable to (any Clip with
            # dialogue_turns/intentional_vocal_events, which the policy
            # correctly exempts, and any pre-P2.2 render this policy never
            # ran against).
            delivery_video = (candidate.artifact_set_json or {}).get("delivery_video") or {}
            delivery_path = delivery_video.get("path") if isinstance(delivery_video, dict) else None
            video_path = _resolve_video_path(
                raw_path=delivery_path or candidate.video_path,
                root=(settings.resolved_comfyui_output_root),
                variant=variant,
            )
        else:
            # T2-H0B: resolve through the same project-aware root the real
            # promotion/approval path used, so a canonical lookup can never
            # silently resolve to a DIFFERENT Project's storage namespace.
            canonical_root = resolve_project_storage_root(
                settings,
                candidate.clip.episode.project.settings_json,
                key="canonical_video_root",
                default=settings.resolved_canonical_video_root,
            )
            video_path = _resolve_video_path(
                raw_path=(candidate.canonical_video_path),
                root=canonical_root,
                variant=variant,
            )

    return FileResponse(
        video_path,
        media_type="video/mp4",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{candidate_id}/evidence/{kind}")
def get_candidate_evidence(
    candidate_id: uuid.UUID,
    kind: EvidenceKind,
    request: Request,
) -> FileResponse:
    """Serve only allow-listed frame evidence from the Candidate namespace."""
    factory = _session_factory(request)
    settings: AppSettings = request.app.state.settings
    with factory() as session:
        if session.get(Candidate, candidate_id) is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
    root = settings.resolved_project_root / "candidate_evidence"
    path = (root / str(candidate_id) / f"{kind}.jpg").resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="candidate evidence does not exist")
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
