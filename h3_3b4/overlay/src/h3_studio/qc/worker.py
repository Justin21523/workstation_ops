from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from pathlib import Path
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, get_settings
from h3_studio.db.models import Candidate, ModelArtifact, QCJob, QCWorkerHeartbeat
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.integrations.runtime.gpu_lease import GPULease, GPULeaseBusyError
from h3_studio.production.qc_jobs import (
    claim_qc_job,
    complete_qc_job,
    fail_qc_job,
    recover_orphaned_qc_jobs,
    requeue_qc_job,
)
from h3_studio.production.qc_reference_resolver import resolve_qc_reference_paths
from h3_studio.qc.contracts import QCInferenceRequest

logger = logging.getLogger(__name__)


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _model_for(session: Session, capability: str) -> ModelArtifact | None:
    return cast(
        ModelArtifact | None,
        session.scalar(
            select(ModelArtifact)
            .where(
                ModelArtifact.status == "AVAILABLE",
                ModelArtifact.capabilities_json.contains([capability]),
            )
            .order_by(ModelArtifact.updated_at.desc())
            .limit(1)
        ),
    )


def _reference_paths(session: Session, candidate: Candidate, project_root: Path) -> tuple[str, ...]:
    metadata = candidate.workflow_snapshot_json or {}
    raw = metadata.get("references", [])
    paths: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            value = item.get("managed_path") or item.get("source_uri") or item.get("path")
            if not isinstance(value, str):
                continue
            path = Path(value).expanduser()
            if not path.is_absolute():
                path = project_root / path
            if path.is_file():
                paths.append(path.resolve().as_posix())
    if paths:
        return tuple(paths)
    # Batch L2.5 Section 5: the per-Candidate generation-time snapshot is
    # empty (older Candidates never captured one) -- fall back to the same
    # authoritative active ReferencePreset the project itself uses, rather
    # than reporting "not configured" when a perfectly good locked
    # reference already exists. Never duplicates a reference per-Candidate.
    return resolve_qc_reference_paths(session, candidate, project_root)


def _video_path(candidate: Candidate, settings: AppSettings) -> str | None:
    """Resolve the backend's relative ComfyUI output namespace safely."""
    if not candidate.video_path:
        return None
    path = Path(candidate.video_path).expanduser()
    if not path.is_absolute():
        path = settings.comfyui_output_root.expanduser() / path
    resolved = path.resolve()
    return resolved.as_posix() if resolved.is_file() else None


async def _run_inference(
    settings: AppSettings,
    request: QCInferenceRequest,
) -> dict[str, Any]:
    source_root = Path(__file__).resolve().parents[2]
    environment = {
        **os.environ,
        "PYTHONPATH": str(source_root),
        "HF_HOME": str(settings.qc_model_cache_root.expanduser()),
        "H3_STUDIO_QC_MODEL_CACHE": str(settings.qc_model_cache_root.expanduser()),
        "H3_STUDIO_QC_VLM_MODEL": str(settings.qc_vlm_model_path.expanduser()),
        "H3_STUDIO_QC_VLM_MMPROJ": str(settings.qc_vlm_mmproj_path.expanduser()),
        "H3_STUDIO_SYNCNET_ROOT": str(settings.qc_syncnet_root.expanduser()),
        "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1",
    }
    lease = GPULease(settings.gpu_lease_path, f"QC:{request.adapter_id}")
    try:
        lease.acquire()
    except GPULeaseBusyError as exc:
        return {
            "adapter_id": request.adapter_id,
            "status": "UNAVAILABLE",
            "error": str(exc),
            "error_code": "QC_GPU_LEASE_BUSY",
            "retryable": True,
        }
    try:
        process = await asyncio.create_subprocess_exec(
            str(settings.qc_inference_python.expanduser()),
            "-m",
            "h3_studio.qc.inference_runner",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            cwd=source_root.parent,
        )
        payload = (json.dumps(request.as_dict()) + "\n").encode()
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout=3600)
        except TimeoutError:
            process.kill()
            await process.wait()
            return {
                "adapter_id": request.adapter_id,
                "status": "UNAVAILABLE",
                "error": "inference timeout",
            }
        if process.returncode != 0:
            return {
                "adapter_id": request.adapter_id,
                "status": "UNAVAILABLE",
                "error": stderr.decode(errors="replace")[-1000:] or "inference process failed",
            }
        try:
            value = json.loads(stdout.decode().splitlines()[-1])
            return cast(dict[str, Any], value)
        except (ValueError, IndexError):
            return {
                "adapter_id": request.adapter_id,
                "status": "UNAVAILABLE",
                "error": "inference runner returned invalid JSON",
            }
    except OSError as exc:
        return {
            "adapter_id": request.adapter_id,
            "status": "UNAVAILABLE",
            "error": str(exc),
        }
    finally:
        lease.release()


def _heartbeat(
    session: Any,
    worker_id: str,
    status: str,
    settings: AppSettings,
    detail: dict[str, Any] | None = None,
) -> None:
    heartbeat = session.scalar(
        select(QCWorkerHeartbeat).where(QCWorkerHeartbeat.worker_id == worker_id)
    )
    if heartbeat is None:
        heartbeat = QCWorkerHeartbeat(worker_id=worker_id, status=status)
        session.add(heartbeat)
    heartbeat.status = status
    heartbeat.pid = os.getpid()
    heartbeat.device = settings.qc_device
    heartbeat.detail_json = dict(detail or {})
    session.commit()


async def process_one(
    session_factory: Any,
    settings: AppSettings,
    worker_id: str,
) -> bool:
    with session_factory() as session:
        recover_orphaned_qc_jobs(session)
        job = claim_qc_job(session, worker_id)
        if job is None:
            _heartbeat(session, worker_id, "IDLE", settings)
            return False
        candidate = session.get(Candidate, job.candidate_id)
        if candidate is None or not candidate.video_path:
            fail_qc_job(
                session, job, "candidate or video artifact is missing", settings.qc_max_retries
            )
            return True
        video_path = _video_path(candidate, settings)
        if video_path is None:
            fail_qc_job(
                session, job, "candidate video artifact cannot be resolved", settings.qc_max_retries
            )
            return True
        _heartbeat(session, worker_id, "RUNNING", settings, {"job_id": str(job.id)})
        model_by_adapter = {
            "face_identity": _model_for(session, "FACE_IDENTITY"),
            "whisper_timeline": _model_for(session, "ASR"),
            "visual_continuity": _model_for(session, "OPTICAL_FLOW"),
            "depth_continuity": _model_for(session, "DEPTH"),
            "vlm_review": _model_for(session, "VLM"),
            # Batch L2 fix: these two adapters were silently unresolvable --
            # model_by_adapter had no entry for them, so model_path always
            # fell through to None and _run_voice_embedding/_run_lip_sync
            # unconditionally reported "... is not configured" even when a
            # matching AVAILABLE ModelArtifact existed. capabilities.py's
            # _SPECS already mapped these correctly; this only wires the
            # same, already-registered capability lookup into request
            # construction -- no new model, no new capability, no schema
            # change.
            "voice_embedding": _model_for(session, "SPEAKER_EMBEDDING"),
            "lip_sync": _model_for(session, "LIP_SYNC"),
        }
        requests = [
            QCInferenceRequest(
                adapter_id=adapter,
                video_path=video_path,
                model_path=(
                    str(settings.qc_vlm_model_path.expanduser())
                    if adapter == "vlm_review" and settings.qc_vlm_model_path.expanduser().is_file()
                    else (
                        model.canonical_path if (model := model_by_adapter.get(adapter)) else None
                    )
                    or (
                        str(settings.model_root / "video" / "whisper" / "large-v3.pt")
                        if adapter == "whisper_timeline"
                        and (settings.model_root / "video" / "whisper" / "large-v3.pt").is_file()
                        else None
                    )
                ),
                reference_paths=_reference_paths(session, candidate, settings.resolved_project_root),
                expected_speakers=tuple(
                    str(item.get("speaker_key"))
                    for item in (candidate.clip_spec_json or {}).get("dialogue_turns", [])
                    if isinstance(item, dict) and item.get("speaker_key")
                ),
                payload={
                    "expected_dialogue": "\n".join(
                        str(item.get("text", ""))
                        for item in (candidate.clip_spec_json or {}).get("dialogue_turns", [])
                        if isinstance(item, dict) and item.get("text")
                    ),
                    "expected_dialogue_sha256": (
                        (candidate.execution_snapshot_json or {}).get("dialogue_sha256")
                        or None
                    ),
                    "silent": not bool((candidate.clip_spec_json or {}).get("dialogue_turns")),
                },
            )
            for adapter in job.requested_adapters_json
        ]
    results = []
    for request in requests:
        result = await _run_inference(settings, request)
        model = model_by_adapter.get(request.adapter_id)
        if model is not None:
            result["model_artifact_id"] = str(model.id)
        results.append(result)
    with session_factory() as session:
        current = session.get(QCJob, job.id)
        if current is not None:
            transient = next(
                (result for result in results if bool(result.get("retryable"))),
                None,
            )
            if transient is not None:
                requeue_qc_job(
                    session,
                    current,
                    str(transient.get("error") or "transient QC resource collision"),
                    settings.qc_max_retries,
                )
            else:
                complete_qc_job(session, current, results)
            _heartbeat(session, worker_id, "IDLE", settings, {"job_id": str(job.id)})
    return True


async def run_worker(settings: AppSettings | None = None) -> None:
    resolved = settings or get_settings()
    engine = create_database_engine(resolved)
    factory = create_session_factory(engine)
    worker_id = _worker_id()
    while True:
        try:
            processed = await process_one(factory, resolved, worker_id)
        except Exception:
            logger.exception("QC worker tick failed")
            processed = False
        if not processed:
            await asyncio.sleep(resolved.qc_poll_interval_sec)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
