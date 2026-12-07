from __future__ import annotations

from fastapi.testclient import TestClient

from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_settings_control_center_persists_profiles_and_runtime_policy(settings, session):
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
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/settings/llm-profiles",
            json={
                "name": "Test LLM",
                "ownership": "EXTERNAL",
                "endpoint": "http://127.0.0.1:8080/v1",
                "model_id": "test.gguf",
                "timeout_sec": 45,
                "retry_count": 1,
                "health_timeout_sec": 8,
                "context_size": 196608,
                "batch_size": 4096,
                "ubatch_size": 1024,
                "flash_attention": True,
                "temperature": 0.6,
                "top_p": 0.75,
                "top_k": 20,
                "min_p": 0.05,
                "repeat_penalty": 1.05,
                "max_tokens": 8192,
            },
        )
        assert created.status_code == 200, created.text
        profile_id = created.json()["id"]
        defaulted = client.post(f"/api/v1/settings/llm-profiles/{profile_id}/set-default")
        assert defaulted.status_code == 200
        policy = client.patch(
            "/api/v1/settings/runtime-policy",
            json={"transition_timeout_sec": 180, "release_llm_before_render": True},
        )
        assert policy.status_code == 200
        center = client.get("/api/v1/settings/control-center")
        assert center.status_code == 200, center.text
        body = center.json()
        assert body["defaults"]["llm_profile_id"] == profile_id
        assert body["runtime_policy"]["transition_timeout_sec"] == 180
        assert body["llm_profiles"][0]["ownership"] == "EXTERNAL"
        assert body["llm_profiles"][0]["batch_size"] == 4096
        assert body["llm_profiles"][0]["flash_attention"] is True
        assert app.state.settings.llm_base_url == "http://127.0.0.1:8080/v1"
        assert app.state.settings.llm_timeout_sec == 45
        assert app.state.settings.llm_max_retries == 1
        assert app.state.settings.llm_temperature == 0.6
        assert app.state.settings.llm_top_p == 0.75
        assert app.state.settings.llm_max_tokens == 8192
