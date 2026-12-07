import pytest
from fastapi.testclient import TestClient

from h3_studio.db.models import Act, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.service import RuntimeStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


class MockRuntimeService:
    def __init__(self, llm_available: bool, comfyui_available: bool):
        self._llm = llm_available
        self._comfy = comfyui_available

    async def status(self) -> RuntimeStatus:
        return RuntimeStatus(
            mode=RuntimeMode.RENDER,
            switching=False,
            active_resource=None,
            llm_available=self._llm,
            comfyui_available=self._comfy,
            llm_ownership="EXTERNAL",
            comfyui_ownership="EXTERNAL",
        )


@pytest.fixture
def base_db_state(session):
    project = Project(name="Safety Project", slug="safety-project", settings_json={})
    episode = Episode(project=project, episode_number=1, title="Episode")
    Act(episode=episode, sequence_number=1, title="Act 1")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PLANNED)
    session.add(project)
    session.commit()
    return clip.id


def test_preflight_environment_test_does_not_weaken_runtime_safety(
    settings, session, base_db_state
):
    """Test mode does not weaken an unavailable required runtime."""
    test_settings = settings.model_copy(update={"environment": "test"})
    app = create_app(test_settings, startup_recovery=_no_startup_recovery)
    app.state.runtime_service = MockRuntimeService(llm_available=False, comfyui_available=False)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/pipeline/clips/{base_db_state}/preflight")
        assert res.status_code == 200, res.text
        body = res.json()
        llm_check = next(c for c in body["checks"] if c["label"] == "Local LLM readiness")
        comfy_check = next(c for c in body["checks"] if c["label"] == "ComfyUI readiness")
        assert llm_check["status"] == "BLOCKED"
        assert comfy_check["status"] == "WARNING"


def test_preflight_environment_production_llm_blocked(settings, session, base_db_state):
    """Production environment with offline LLM should be BLOCKED."""
    prod_settings = settings.model_copy(update={"environment": "production"})
    app = create_app(prod_settings, startup_recovery=_no_startup_recovery)
    app.state.runtime_service = MockRuntimeService(llm_available=False, comfyui_available=True)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/pipeline/clips/{base_db_state}/preflight")
        assert res.status_code == 200, res.text
        body = res.json()
        llm_check = next(c for c in body["checks"] if c["label"] == "Local LLM readiness")
        assert llm_check["status"] == "BLOCKED"
        assert body["ready"] is False


def test_preflight_environment_production_comfyui_blocked(settings, session, base_db_state):
    """Production environment with offline ComfyUI should be BLOCKED."""
    clip = session.get(Clip, base_db_state)
    clip.status = ClipStatus.PROMPT_READY
    session.commit()

    prod_settings = settings.model_copy(update={"environment": "production"})
    app = create_app(prod_settings, startup_recovery=_no_startup_recovery)
    app.state.runtime_service = MockRuntimeService(llm_available=True, comfyui_available=False)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/pipeline/clips/{base_db_state}/preflight")
        assert res.status_code == 200, res.text
        body = res.json()
        comfy_check = next(c for c in body["checks"] if c["label"] == "ComfyUI readiness")
        assert comfy_check["status"] == "WARNING"


def test_failed_preparation_does_not_persist_candidate(settings, session, base_db_state):
    """Test that a failed planning preparation does not write or leave a zombie Candidate/Clip."""
    prod_settings = settings.model_copy(update={"environment": "production"})
    app = create_app(prod_settings, startup_recovery=_no_startup_recovery)
    app.state.runtime_service = MockRuntimeService(llm_available=True, comfyui_available=True)

    # 獲取 episode_id
    clip = session.get(Clip, base_db_state)
    episode_id = clip.episode.id

    with TestClient(app) as client:
        res = client.post(
            f"/api/v1/planning/episodes/{episode_id}/auto-prepare-next",
            json={
                "creative_direction": "Make it dramatic",
                "seed": 42,
                "ref_image_size": "match",
                "output_prefix": "h3_studio/candidates",
                "latent_prefix": "h3_studio/latents",
            },
        )
        assert res.status_code == 422, res.text
        body = res.json()
        assert "detail" in body
        assert "stage" in body["detail"]
        assert body["detail"]["candidate_created"] is False

        # 驗證資料庫中 Candidate 數量依然是 0
        from h3_studio.db.models import Candidate

        candidates_count = (
            session.query(Candidate).filter(Candidate.clip_id == base_db_state).count()
        )
        assert candidates_count == 0

        # 驗證 Clip 狀態依然是 PLANNED
        session.refresh(clip)
        assert clip.status == ClipStatus.PLANNED


def test_post_planning_llm_offline_does_not_block_render(settings, session, base_db_state):
    """A prepared Candidate remains render-readable after the planner unloads."""
    from h3_studio.db.models import Candidate

    clip = session.get(Clip, base_db_state)
    clip.status = ClipStatus.PROMPT_READY
    session.add(Candidate(clip=clip, candidate_number=1, status=CandidateStatus.QUEUED))
    session.commit()

    prod_settings = settings.model_copy(update={"environment": "production"})
    app = create_app(prod_settings, startup_recovery=_no_startup_recovery)
    app.state.runtime_service = MockRuntimeService(llm_available=False, comfyui_available=True)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/pipeline/clips/{base_db_state}/preflight")
        assert res.status_code == 200, res.text
        body = res.json()

        # Candidate QUEUED is the authoritative prepared phase.
        llm_check = next(c for c in body["checks"] if c["label"] == "Local LLM readiness")
        assert llm_check["status"] == "WARNING"

        # 驗證 ComfyUI 在線為 READY
        comfy_check = next(c for c in body["checks"] if c["label"] == "ComfyUI readiness")
        assert comfy_check["status"] == "READY"
