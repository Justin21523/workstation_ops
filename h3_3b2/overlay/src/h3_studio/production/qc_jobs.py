from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    CandidateQualityReportRecord,
    QCJob,
    QCJobEvent,
    QCWorkerHeartbeat,
)
from h3_studio.notifications import enqueue_notification
from h3_studio.production.content_profile import motion_class_from_proxy
from h3_studio.production.model_registry import sha256_file
from h3_studio.production.post_render_quality import (
    augment_temporal_with_flow_evidence,
    candidate_quality_report,
    media_quality,
    speech_quality,
    temporal_drift_quality,
    visual_continuity_quality,
)

DEFAULT_ADAPTERS = (
    "face_identity",
    "whisper_timeline",
    "speaker_diarization",
    "voice_embedding",
    "lip_sync",
    "visual_continuity",
    "depth_continuity",
    "vlm_review",
)


def _job_status_for_quality(
    quality_status: str,
    adapter_status: str,
) -> tuple[str, bool]:
    """Map post-render quality authority to durable QC job semantics."""

    if quality_status == "BLOCKING":
        return "FAIL", False
    if quality_status == "WARNING":
        return "PASS_WITH_WARNING", False
    if quality_status == "NOT_EVALUATED":
        return "UNAVAILABLE", False
    return ("PASS" if adapter_status == "PASS" else adapter_status), True


def _video_checksum(candidate: Candidate) -> str | None:
    if not candidate.video_path:
        return None
    try:
        path = Path(candidate.video_path).expanduser()
        if not path.is_absolute():
            path = Path("/mnt/c/ai_tools/comfyui/output") / path
        return sha256_file(path.resolve())
    except OSError:
        return None


def refresh_post_render_quality_evidence(candidate: Candidate) -> dict[str, Any]:
    """Reconcile media/frame evidence for artifacts produced by older workers."""
    output = dict(candidate.output_metadata_json or {})
    raw_frames = output.get("continuity_frames")
    frames = (
        [
            Path(str(raw_frames[key]))
            for key in ("frame_000", "frame_025", "frame_050", "frame_075", "frame_100")
            if isinstance(raw_frames, dict) and raw_frames.get(key)
        ]
        if isinstance(raw_frames, dict)
        else []
    )
    video_path = Path(candidate.video_path).expanduser() if candidate.video_path else None
    if video_path is not None and not video_path.is_absolute():
        video_path = Path("/mnt/c/ai_tools/comfyui/output") / video_path
    if video_path is None or not video_path.is_file():
        return {"media": {"status": "NOT_EVALUATED", "code": "MEDIA_ARTIFACT_NOT_AVAILABLE"}}
    previous_frame: Path | None = None
    previous = candidate.clip.previous_canonical_clip
    previous_candidate = previous.canonical_candidate if previous is not None else None
    if previous_candidate is not None:
        previous_output = dict(previous_candidate.output_metadata_json or {})
        previous_frames = previous_output.get("continuity_frames")
        if isinstance(previous_frames, dict) and previous_frames.get("last_frame"):
            previous_frame = Path(str(previous_frames["last_frame"]))
    return {
        "media": media_quality(video_path),
        "visual_continuity": visual_continuity_quality(
            previous_frame=previous_frame,
            current_frame=Path(str(raw_frames["frame_000"]))
            if isinstance(raw_frames, dict) and raw_frames.get("frame_000")
            else None,
        ),
        "temporal": temporal_drift_quality(
            frames,
            transition_authorized=bool(
                (candidate.qc_review_json or {}).get("temporal_transition_authorized", False)
            ),
        ),
    }
def enqueue_qc_job(
    session: Session,
    candidate: Candidate,
    *,
    adapters: tuple[str, ...] = DEFAULT_ADAPTERS,
    idempotency_key: str | None = None,
) -> QCJob:
    video_checksum = _video_checksum(candidate)
    key = (
        idempotency_key
        or hashlib.sha256(
            f"{candidate.id}:{video_checksum}:{','.join(adapters)}".encode()
        ).hexdigest()
    )
    existing = session.scalar(select(QCJob).where(QCJob.idempotency_key == key))
    if existing is not None:
        return existing
    job = QCJob(
        candidate_id=candidate.id,
        input_checksum=video_checksum,
        requested_adapters_json=list(adapters),
        status="QUEUED",
        idempotency_key=key,
        result_json={},
    )
    session.add(job)
    session.flush()
    enqueue_notification(
        session,
        event_key=f"qc-queued-{job.id}",
        event_type="QC_QUEUED",
        title="Automatic QC queued",
        body=f"Candidate {candidate.candidate_number} is waiting for model-backed QC.",
        target={"candidate_id": str(candidate.id), "qc_job_id": str(job.id)},
        channels=("desktop", "discord"),
    )
    return job


def claim_qc_job(session: Session, worker_id: str) -> QCJob | None:
    now = datetime.now(UTC).replace(tzinfo=None)
    job = session.scalar(
        select(QCJob)
        .where(
            QCJob.status == "QUEUED",
            (QCJob.retry_after.is_(None) | (QCJob.retry_after <= now)),
        )
        .order_by(QCJob.created_at)
        .limit(1)
    )
    if job is None:
        return None
    job.status = "RUNNING"
    job.worker_id = worker_id
    job.started_at = now
    session.commit()
    return job


def recover_orphaned_qc_jobs(
    session: Session, *, stale_after_sec: int = 60
) -> int:
    """Return jobs owned by a dead/non-running worker to the durable queue.

    A worker can disappear after claiming a job and before persisting results.
    The job has no external side effect, so it is safe to retry; the heartbeat
    is the authority used to avoid stealing a live inference.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    cutoff = now - timedelta(seconds=stale_after_sec)
    jobs = list(
        session.scalars(
            select(QCJob).where(
                QCJob.status == "RUNNING",
                QCJob.started_at.is_not(None),
                QCJob.started_at <= cutoff,
            )
        )
    )
    recovered = 0
    for job in jobs:
        if not job.worker_id:
            worker_alive = False
        else:
            heartbeat = session.scalar(
                select(QCWorkerHeartbeat).where(
                    QCWorkerHeartbeat.worker_id == job.worker_id
                )
            )
            worker_alive = bool(
                heartbeat is not None
                and heartbeat.status == "RUNNING"
                and heartbeat.last_seen_at is not None
                and heartbeat.last_seen_at >= cutoff
            )
        if worker_alive:
            continue
        job.status = "QUEUED"
        job.worker_id = None
        job.started_at = None
        job.error_message = "Recovered after QC worker heartbeat became stale"
        job.updated_at = now
        recovered += 1
    if recovered:
        session.commit()
    return recovered


def complete_qc_job(
    session: Session,
    job: QCJob,
    results: list[dict[str, Any]],
) -> None:
    statuses = {str(item.get("status")) for item in results}
    if "FAIL" in statuses:
        status = "FAIL"
    elif "UNAVAILABLE" in statuses:
        status = "UNAVAILABLE"
    elif "REVIEW_REQUIRED" in statuses:
        status = "REVIEW_REQUIRED"
    elif "PASS_WITH_WARNING" in statuses:
        status = "PASS_WITH_WARNING"
    else:
        status = "PASS"
    candidate = session.get(Candidate, job.candidate_id)
    quality_components: dict[str, dict[str, Any]] = {}
    if candidate is not None:
        quality_components.update(refresh_post_render_quality_evidence(candidate))
    motion_mean_from_adapter: float | None = None
    raft_pair_mean_flow: dict[str, float] | None = None
    for result in results:
        adapter_id = str(result.get("adapter_id", "unknown"))
        raw_evidence = result.get("evidence")
        evidence: dict[str, Any] = raw_evidence if isinstance(raw_evidence, dict) else {}
        if adapter_id in {"visual_continuity", "depth_continuity"}:
            raw_metrics = result.get("metrics")
            if isinstance(raw_metrics, dict) and isinstance(raw_metrics.get("motion_mean"), (int, float)):
                motion_mean_from_adapter = float(raw_metrics["motion_mean"])
            if adapter_id == "visual_continuity" and isinstance(raw_metrics, dict):
                raw_pair_mean_flow = raw_metrics.get("pair_mean_flow")
                if isinstance(raw_pair_mean_flow, dict):
                    raft_pair_mean_flow = {
                        str(label): float(value)
                        for label, value in raw_pair_mean_flow.items()
                        if isinstance(value, (int, float))
                    }
        if adapter_id == "whisper_timeline":
            expected = "\n".join(
                str(item.get("text", ""))
                for item in ((candidate.clip_spec_json if candidate else {}) or {}).get("dialogue_turns", [])
                if isinstance(item, dict) and item.get("text")
            )
            observed = evidence.get("observed_transcript")
            raw_segments = evidence.get("segments")
            quality_components["speech_adherence"] = speech_quality(
                expected_text=expected,
                observed_transcript=str(observed) if observed is not None else None,
                expected_sha256=(candidate.execution_snapshot_json or {}).get("dialogue_sha256") if candidate else None,
                silent=not bool(expected),
                segments=raw_segments if isinstance(raw_segments, list) else None,
                audio_path=(
                    Path("/mnt/c/ai_tools/comfyui/output") / Path(candidate.video_path)
                    if candidate is not None and candidate.video_path
                    and not Path(candidate.video_path).is_absolute()
                    else Path(candidate.video_path) if candidate is not None and candidate.video_path else None
                ),
            )
        else:
            # "visual_continuity" is already the deterministic
            # previous-Clip/current-Clip boundary proxy built by
            # refresh_post_render_quality_evidence above -- the RAFT
            # intra-Clip flow adapter of the same adapter_id must not
            # clobber it. Its evidence is merged into "temporal" below
            # instead (LF2-R4T-F13 section N).
            component_key = {
                "voice_embedding": "voice_identity",
                "speaker_diarization": "speaker_identity",
                "visual_continuity": "visual_continuity_flow",
            }.get(adapter_id, adapter_id)
            quality_components[component_key] = {
                "status": {
                    "PASS": "PASS",
                    "PASS_WITH_WARNING": "WARNING",
                    "FAIL": "BLOCKING",
                    "REVIEW_REQUIRED": "WARNING",
                    "UNAVAILABLE": "NOT_EVALUATED",
                }.get(str(result.get("status")), "NOT_EVALUATED"),
                "adapter_status": result.get("status"),
                "error": result.get("error"),
            }
    if "temporal" in quality_components and raft_pair_mean_flow:
        quality_components["temporal"] = augment_temporal_with_flow_evidence(
            quality_components["temporal"],
            pair_mean_flow=raft_pair_mean_flow,
            transition_authorized=bool(
                (candidate.qc_review_json or {}).get("temporal_transition_authorized", False)
                if candidate is not None
                else False
            ),
        )
    unified_report = (
        candidate_quality_report(candidate_id=str(job.candidate_id), components=quality_components)
        if quality_components
        else {"candidate_id": str(job.candidate_id), "overall_status": "NOT_EVALUATED", "components": {}}
    )
    # Adapter status is not the production quality status. Whisper can
    # successfully transcribe an *unexpected* line, so the adapter itself is
    # PASS while the silent-contract component is BLOCKING. Persist the
    # quality result as the job result used by automation.
    quality_status = str(unified_report.get("overall_status", "NOT_EVALUATED"))
    status, auto_progression_allowed = _job_status_for_quality(quality_status, status)
    job.status = "COMPLETED"
    job.completed_at = datetime.now(UTC).replace(tzinfo=None)
    job.result_json = {
        "schema_version": 1,
        "status": status,
        "quality_status": quality_status,
        "auto_progression_allowed": auto_progression_allowed,
        "manual_review_allowed": True,
        "adapter_results": results,
    }
    for result in results:
        raw_model_artifact_id = result.get("model_artifact_id")
        model_artifact_id: uuid.UUID | None = None
        if raw_model_artifact_id:
            try:
                model_artifact_id = (
                    raw_model_artifact_id
                    if isinstance(raw_model_artifact_id, uuid.UUID)
                    else uuid.UUID(str(raw_model_artifact_id))
                )
            except (TypeError, ValueError):
                model_artifact_id = None
        session.add(
            QCJobEvent(
                job_id=job.id,
                adapter_id=str(result.get("adapter_id", "unknown")),
                adapter_version=str(result.get("adapter_version", "unknown")),
                model_artifact_id=model_artifact_id,
                status=str(result.get("status", "UNAVAILABLE")),
                score=result.get("score"),
                metrics_json=dict(result.get("metrics", {})),
                evidence_json=dict(result.get("evidence", {})),
                error_message=result.get("error"),
                duration_ms=result.get("duration_ms"),
            )
        )
    if candidate is not None:
        candidate.qc_review_json = {
            **dict(candidate.qc_review_json or {}),
            "advanced": job.result_json,
            "evaluated_at": datetime.now(UTC).isoformat(),
            "candidate_quality_report": unified_report,
        }
        if motion_mean_from_adapter is not None:
            # LF2-R4T-F13 section L: fill in motion_class now that the
            # visual-continuity proxy's motion_mean is available -- the
            # prepare-time profile (candidate_generation.py) has no render
            # yet to measure motion from.
            existing_profile = dict(
                (candidate.telemetry_json or {}).get("content_profile") or {}
            )
            motion_class, motion_basis = motion_class_from_proxy(motion_mean_from_adapter)
            existing_profile["motion_class"] = motion_class
            existing_profile["motion_class_basis"] = motion_basis
            candidate.telemetry_json = {
                **dict(candidate.telemetry_json or {}),
                "content_profile": existing_profile,
            }
        # F8 Section 2: QC evidence belongs on the artifact set, not only on
        # the free-form qc_review_json blob, so it survives a delivery-audio
        # rewrite untouched.
        components = quality_components
        speech_component = components.get("speech_adherence") or {}
        artifact_set = dict(candidate.artifact_set_json or {})
        artifact_set.update(
            {
                "whisper_transcript": speech_component.get("observed_transcript"),
                "speech_qc": speech_component,
                "voice_qc": components.get("voice_identity") or {"status": "NOT_EVALUATED"},
                "temporal_qc": components.get("temporal") or {},
                "visual_qc": components.get("visual_continuity") or {},
            }
        )
        candidate.artifact_set_json = artifact_set
        if speech_component.get("classification"):
            candidate.canonical_safety_status = (
                "BLOCKING"
                if speech_component.get("status") == "BLOCKING"
                else "PASS"
            )
        report_row = session.scalar(
            select(CandidateQualityReportRecord).where(
                CandidateQualityReportRecord.candidate_id == candidate.id,
                CandidateQualityReportRecord.revision == 1,
            )
        )
        previous_components = (
            dict(report_row.components_json or {}) if report_row is not None else {}
        )
        merged_report = candidate_quality_report(
            candidate_id=str(candidate.id),
            components={**previous_components, **quality_components},
        )
        if report_row is None:
            report_row = CandidateQualityReportRecord(
                candidate_id=candidate.id,
                revision=1,
                overall_status=str(merged_report["overall_status"]),
                components_json=dict(merged_report.get("components") or {}),
                report_hash=hashlib.sha256(
                    json.dumps(merged_report, sort_keys=True, default=str).encode("utf-8")
                ).hexdigest(),
            )
            session.add(report_row)
        else:
            report_row.overall_status = str(merged_report["overall_status"])
            report_row.components_json = dict(merged_report.get("components") or {})
            report_row.report_hash = hashlib.sha256(
                json.dumps(merged_report, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
        candidate.qc_review_json["candidate_quality_report"] = merged_report
        enqueue_notification(
            session,
            event_key=f"qc-complete-{job.id}",
            event_type="QC_COMPLETE",
            title=f"Automatic QC {status}",
            body=f"Candidate {candidate.candidate_number} automatic QC finished with {status}.",
            target={"candidate_id": str(candidate.id), "qc_job_id": str(job.id)},
            severity="ERROR" if status in {"FAIL", "BLOCKED"} else "INFO",
            channels=("desktop", "discord"),
        )
    session.commit()


def fail_qc_job(session: Session, job: QCJob, error: str, max_retries: int) -> None:
    job.retry_count += 1
    if job.retry_count <= max_retries:
        job.status = "QUEUED"
        delay_seconds = min(300, 2**job.retry_count)
        job.retry_after = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=delay_seconds)
    else:
        job.status = "FAILED"
        job.completed_at = datetime.now(UTC).replace(tzinfo=None)
    job.error_message = error[:1000]
    session.commit()


def requeue_qc_job(
    session: Session,
    job: QCJob,
    error: str,
    max_retries: int,
) -> None:
    """Return a transient resource collision to the durable QC queue.

    A GPU lease collision is not a completed QC result. Finalizing it as
    ``UNAVAILABLE`` makes Autopilot wait forever and hides a recoverable
    worker race. The retry receipt remains on the same idempotent job.
    """

    job.retry_count += 1
    job.worker_id = None
    job.started_at = None
    job.error_message = error[:1000]
    if job.retry_count <= max_retries:
        job.status = "QUEUED"
        job.retry_after = datetime.now(UTC).replace(tzinfo=None) + timedelta(
            seconds=min(60, 2**job.retry_count)
        )
        job.completed_at = None
    else:
        job.status = "FAILED"
        job.completed_at = datetime.now(UTC).replace(tzinfo=None)
    session.commit()
