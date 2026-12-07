from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus, RenderJobStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def _make_test_client(settings: AppSettings) -> TestClient:
    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0,
            reconciled=0,
            unresolved=0,
            interrupted=0,
            failed=0,
            items=(),
        )

    app = create_app(settings, startup_recovery=no_recovery)
    return TestClient(app)


def test_operations_readiness_endpoint_structure(settings: AppSettings, session: Session) -> None:
    with _make_test_client(settings) as client:
        response = client.get("/api/v1/operations/readiness")
        assert response.status_code == 200, response.text
        data = response.json()

        # Core keys
        assert "ready" in data
        assert "readiness_state" in data
        assert "timestamp" in data
        assert "services" in data
        assert "storage" in data
        assert "resources" in data
        assert "h3_compatibility" in data
        assert "checks" in data
        assert "active_production_blocking" in data
        assert data["active_production_blocking"] is False

        # Service status items
        services = data["services"]
        for key in ("backend", "database", "llm", "comfyui", "asr_qc", "discord", "notifications"):
            assert key in services
            assert "name" in services[key]
            assert "status" in services[key]
            assert "healthy" in services[key]

        # No secret leakage
        raw_text = response.text
        assert "secret" not in raw_text.lower()
        assert "token" not in raw_text.lower() or "max_tokens" in raw_text or "token" not in raw_text

        # Checks array contains structured items
        checks = data["checks"]
        assert isinstance(checks, list)
        check_ids = [c["id"] for c in checks]
        assert "database" in check_ids
        assert "storage" in check_ids
        assert "comfyui" in check_ids
        assert "llm" in check_ids


def test_operations_bring_online_idempotent(settings: AppSettings, session: Session) -> None:
    with _make_test_client(settings) as client:
        # First call
        res1 = client.post("/api/v1/operations/bring-online")
        assert res1.status_code == 200, res1.text
        data1 = res1.json()
        assert "steps" in data1
        assert "readiness" in data1
        steps = {s["step"]: s["status"] for s in data1["steps"]}
        assert "active_production_check" in steps
        assert "database_validation" in steps
        assert "storage_validation" in steps
        assert "comfyui_connection" in steps
        assert "h3_compatibility" in steps
        assert "llm_lifecycle" in steps

        # Second call (idempotent)
        res2 = client.post("/api/v1/operations/bring-online")
        assert res2.status_code == 200, res2.text
        data2 = res2.json()
        assert data2["steps"] is not None


def test_operations_test_notification_endpoint(settings: AppSettings, session: Session) -> None:
    with _make_test_client(settings) as client:
        response = client.post("/api/v1/operations/test-notification")
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["dispatched"] is True
        assert "event_id" in data
        assert "channels" in data
        assert "desktop" in data["channels"]


def test_llm_and_comfyui_connectivity_tests(settings: AppSettings, session: Session) -> None:
    with _make_test_client(settings) as client:
        # LLM test
        llm_res = client.post("/api/v1/operations/llm/test")
        assert llm_res.status_code == 200, llm_res.text
        llm_data = llm_res.json()
        assert "latency_ms" in llm_data
        assert "endpoint" in llm_data

        # ComfyUI test
        comfy_res = client.post("/api/v1/operations/comfyui/test")
        assert comfy_res.status_code == 200, comfy_res.text
        comfy_data = comfy_res.json()
        assert "latency_ms" in comfy_data
        assert "endpoint" in comfy_data


def test_active_render_blocks_unsafe_runtime_actions(settings: AppSettings, session: Session) -> None:
    project = Project(name="M4 Test Project", slug=f"m4-{uuid.uuid4().hex[:6]}")
    episode = Episode(
        project=project,
        episode_number=1,
        title="M4 Episode",
        target_runtime_sec=60,
        production_status=ProductionStatus.GENERATING,
    )
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.GENERATING)
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.GENERATING,
        seed=12345,
    )
    job_id = uuid.uuid4()
    job = RenderJob(
        id=job_id,
        candidate=candidate,
        status=RenderJobStatus.RUNNING,
        backend_key="comfyui",
    )
    session.add(project)
    session.add(job)
    session.commit()

    with _make_test_client(settings) as client:
        # 1. Readiness reports active production blocking
        readiness_res = client.get("/api/v1/operations/readiness")
        assert readiness_res.status_code == 200
        readiness_data = readiness_res.json()
        assert readiness_data["active_production_blocking"] is True
        assert str(job_id) in (readiness_data["active_production_detail"] or "")

        # 2. runtime release is blocked (409)
        release_res = client.post("/api/v1/runtime/release")
        assert release_res.status_code == 409
        assert "blocked" in release_res.json()["detail"].lower()

        # 3. runtime switch to IDLE is blocked (409)
        switch_res = client.post("/api/v1/runtime/switch", json={"mode": "IDLE"})
        assert switch_res.status_code == 409
        assert "blocked" in switch_res.json()["detail"].lower()

        # 4. runtime switch to LLM is blocked (409)
        switch_llm_res = client.post("/api/v1/runtime/switch", json={"mode": "LLM"})
        assert switch_llm_res.status_code == 409

        # 5. ComfyUI stop is blocked (409)
        comfy_stop_res = client.post("/api/v1/runtime/comfyui/stop")
        assert comfy_stop_res.status_code == 409

        # 6. ComfyUI free memory is blocked (409)
        free_mem_res = client.post("/api/v1/runtime/comfyui/free-memory")
        assert free_mem_res.status_code == 409

        # 7. Prepare planning is blocked (409)
        plan_res = client.post("/api/v1/runtime/prepare-planning")
        assert plan_res.status_code == 409


def test_operations_readiness_without_active_episode(settings: AppSettings, session: Session) -> None:
    """Operations readiness must succeed as a global studio check without requiring episode context."""
    with _make_test_client(settings) as client:
        res = client.get("/api/v1/operations/readiness")
        assert res.status_code == 200
        data = res.json()
        assert "services" in data
        assert "storage" in data
        assert "checks" in data
        # Ensure it does NOT return a 404 or require episode_id parameter
        assert data["readiness_state"] in ("READY", "WARNING", "BLOCKED")


def test_operations_notification_failure_does_not_block_production(settings: AppSettings, session: Session) -> None:
    """Notification/Discord unconfigured state must remain advisory and not block core production."""
    with _make_test_client(settings) as client:
        res = client.get("/api/v1/operations/readiness")
        assert res.status_code == 200
        data = res.json()
        # Discord check (if in checks) should not be BLOCKED merely for unconfigured state
        for check in data["checks"]:
            if check["category"] in ("Remote", "Notification"):
                assert check["status"] != "BLOCKED"


def test_operations_secret_redaction(settings: AppSettings, session: Session) -> None:
    """Settings and operations APIs must never expose bot tokens or raw credentials."""
    with _make_test_client(settings) as client:
        res_ops = client.get("/api/v1/operations/readiness")
        assert res_ops.status_code == 200
        assert "bot_token" not in res_ops.text.lower()
        assert "api_key" not in res_ops.text.lower()

        res_settings = client.get("/api/v1/settings")
        assert res_settings.status_code == 200
        assert "bot_token" not in res_settings.text.lower()
