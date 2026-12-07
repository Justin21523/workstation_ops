from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from h3_studio.db.models import Project
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


@pytest.fixture
def app(settings):
    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0,
            reconciled=0,
            unresolved=0,
            interrupted=0,
            failed=0,
            items=(),
        )

    return create_app(settings, startup_recovery=no_recovery)


def test_studio_routes_are_registered(app):
    paths = set(app.openapi()["paths"])
    assert "/api/v1/studio/projects" in paths
    assert "/api/v1/studio/episodes/{episode_id}" in paths
    assert "/api/v1/backends/comfyui/workflow-controls/{profile_key}" in paths


def test_workflow_controls_endpoint_projects_golden_template(app):
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/backends/comfyui/workflow-controls/h3_continue_voicelock_22_5"
        )

    assert response.status_code == 200, response.text
    body = response.json()
    controls = {item["key"]: item for item in body["controls"]}
    assert body["template_filename"] == (
        "H3_LONGFORM_REF2VA_02_CONTINUE_FULLREF_VOICELOCK_SPEAKER_SWITCH_5CTX_16GB.json"
    )
    assert controls["audio_context"]["effective_value"] == 5
    assert controls["audio_context"]["source"] == "TEMPLATE"
    assert controls["latent_index"]["source"] == "RUNTIME_DERIVED"
    assert "node_id" not in body


def test_create_and_update_episode(app, session):
    project = Project(name="Demo", slug="demo", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={
                "episode_number": 1,
                "title": "Pilot",
                "target_runtime_sec": 90,
            },
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["settings"]["automation_mode"] == "AUTO"

        response = client.patch(
            f"/api/v1/studio/episodes/{created['id']}",
            json={
                "title": "Pilot Revised",
                "target_runtime_sec": 120,
                "settings_patch": {
                    "language": "zh-TW",
                    "pacing": "slow",
                    "automation_mode": "MANUAL",
                },
                "expected_updated_at": created["updated_at"],
            },
        )
        assert response.status_code == 200, response.text
        updated = response.json()
        assert updated["title"] == "Pilot Revised"
        assert updated["target_runtime_sec"] == 120
        assert updated["settings"]["language"] == "zh-TW"
        assert updated["settings"]["pacing"] == "slow"
        assert updated["settings"]["automation_mode"] == "MANUAL"

        reloaded = client.get(f"/api/v1/studio/episodes/{created['id']}")
        assert reloaded.status_code == 200
        assert reloaded.json()["settings"]["language"] == "zh-TW"

        response = client.patch(
            f"/api/v1/studio/episodes/{created['id']}",
            json={
                "title": "Stale",
                "expected_updated_at": created["updated_at"],
            },
        )
        assert response.status_code == 409


def test_project_save_and_multiple_episodes_are_independent(app, session):
    project = Project(name="Editable project", slug="editable-project", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        saved = client.patch(
            f"/api/v1/studio/projects/{project.id}",
            json={
                "name": "Edited project",
                "description": "Updated from the project editor",
                "settings_patch": {"language": "zh-TW", "fps": 30},
                "expected_updated_at": project.updated_at.isoformat(),
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["name"] == "Edited project"
        assert saved.json()["settings"]["fps"] == 30

        first = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 1, "title": "Episode One", "target_runtime_sec": 60},
        )
        second = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 2, "title": "Episode Two", "target_runtime_sec": 90},
        )
        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert first.json()["id"] != second.json()["id"]

        third = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"title": "Episode Three", "target_runtime_sec": 120},
        )
        assert third.status_code == 201, third.text
        assert third.json()["episode_number"] == 3

        detail = client.get(f"/api/v1/review/projects/{project.id}")
        assert detail.status_code == 200, detail.text
        assert [(item["episode_number"], item["title"]) for item in detail.json()["episodes"]] == [
            (1, "Episode One"),
            (2, "Episode Two"),
            (3, "Episode Three"),
        ]


def test_create_episode_requires_explicit_target_runtime(app, session):
    project = Project(name="Explicit runtime", slug="explicit-runtime", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 1, "title": "No implicit runtime"},
        )

    assert response.status_code == 422


def test_duplicate_episode_number_is_structured_and_unused_episode_can_be_deleted(app, session):
    project = Project(name="Episode lifecycle", slug="episode-lifecycle", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)
    with TestClient(app) as client:
        first = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 1, "title": "One", "target_runtime_sec": 60},
        )
        assert first.status_code == 201
        duplicate = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 1, "title": "Duplicate", "target_runtime_sec": 60},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["code"] == "EPISODE_NUMBER_CONFLICT"
        deleted = client.delete(f"/api/v1/studio/episodes/{first.json()['id']}")
        assert deleted.status_code == 200, deleted.text
        assert client.get(f"/api/v1/studio/episodes/{first.json()['id']}").status_code == 404


def test_effective_settings_resolve_episode_over_project_and_preserve_legacy_keys(app, session):
    project = Project(
        name="Settings project",
        slug="settings-project",
        settings_json={"language": "zh-TW", "fps": 30, "legacy_flag": True},
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        created = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={
                "episode_number": 1,
                "title": "Settings episode",
                "target_runtime_sec": 660,
                "settings": {"clip_duration_sec": 6, "language": "en", "legacy_episode": "kept"},
            },
        )
        assert created.status_code == 201, created.text
        episode = created.json()

        effective = client.get(f"/api/v1/studio/episodes/{episode['id']}/effective-settings")
        assert effective.status_code == 200, effective.text
        values = {item["key"]: item for item in effective.json()["values"]}
        assert values["target_runtime_sec"]["value"] == 660
        assert values["target_runtime_sec"]["source"] == "EPISODE"
        assert values["language"]["value"] == "en"
        assert values["language"]["source"] == "EPISODE"
        assert values["fps"]["value"] == 30
        assert values["fps"]["source"] == "PROJECT"

        patched = client.patch(
            f"/api/v1/studio/episodes/{episode['id']}",
            json={"settings_clear": ["language"], "expected_updated_at": episode["updated_at"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["settings"]["legacy_episode"] == "kept"


def test_invalid_typed_production_settings_are_rejected(app, session):
    project = Project(name="Validation project", slug="validation-project", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={
                "episode_number": 1,
                "title": "Invalid settings",
                "target_runtime_sec": 90,
                "settings": {"resolution": "not-a-resolution"},
            },
        )
    assert response.status_code == 422


def test_builtin_workflow_registry_materializes_stable_profiles(app, session):
    project = Project(
        name="Workflow registry project",
        slug="workflow-registry-project",
        settings_json={
            "workflow_profile": "CONTINUE — FullRef VoiceLock 22/22",
        },
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        profiles = client.get(f"/api/v1/projects/{project.id}/references/workflows")
        assert profiles.status_code == 200, profiles.text
        by_key = {item["key"]: item for item in profiles.json()}
        assert set(by_key) >= {
            "h3_start_voicelock",
            "h3_continue_voicelock_22_22",
            "h3_continue_voicelock_22_5",
        }

        created = client.post(
            f"/api/v1/studio/projects/{project.id}/episodes",
            json={"episode_number": 1, "title": "Registry episode", "target_runtime_sec": 660},
        )
        assert created.status_code == 201, created.text
        effective = client.get(f"/api/v1/studio/episodes/{created.json()['id']}/effective-settings")
        assert effective.status_code == 200, effective.text
        body = effective.json()
        assert body["workflow_set_key"] == "h3_longform_ref2va_fullref_voicelock_16gb"
        assert body["workflow_set_source"] == "PROJECT_LEGACY_PROFILE"
        assert body["workflow_profile_key"] is None
        values = {item["key"]: item for item in body["values"]}
        assert values["workflow_set_key"]["value"] == body["workflow_set_key"]
        assert values["workflow_profile"]["state"] == "NA"

        readiness = client.get(f"/api/v1/studio/episodes/{created.json()['id']}/readiness")
        assert readiness.status_code == 200, readiness.text
        readiness_body = readiness.json()
        assert readiness_body["ready"] is False
        assert any(item["key"] == "references" for item in readiness_body["items"])

        presets = client.get("/api/v1/studio/presets")
        assert presets.status_code == 200, presets.text
        assert presets.json()[0]["settings"]["workflow_set_key"] == (
            "h3_longform_ref2va_fullref_voicelock_16gb"
        )


def test_production_config_is_aggregated_by_workflow_set_and_role(app, session):
    project = Project(
        name="B2 config",
        slug="b2-config",
        settings_json={
            "workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb",
            "ref_image_size": "max",
        },
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        response = client.get(f"/api/v1/studio/projects/{project.id}/production-config")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workflow_set"]["key"] == "h3_longform_ref2va_fullref_voicelock_16gb"
    assert set(body["role_projections"]) == {"START", "CONTINUE", "SPEAKER_FIX"}
    start = {item["key"]: item for item in body["role_projections"]["START"]["controls"]}
    continue_controls = {
        item["key"]: item for item in body["role_projections"]["CONTINUE"]["controls"]
    }
    speaker_fix = {
        item["key"]: item for item in body["role_projections"]["SPEAKER_FIX"]["controls"]
    }
    assert start["ref_image_size"]["effective_value"] == "max"
    assert start["ref_image_size"]["source"] == "PROJECT"
    assert continue_controls["video_context"]["effective_value"] == 22
    assert continue_controls["audio_context"]["effective_value"] == 22
    assert speaker_fix["video_context"]["effective_value"] == 22
    assert speaker_fix["audio_context"]["effective_value"] == 5


def test_production_override_rejects_partial_and_protected_controls(app, session):
    project = Project(
        name="B2 boundaries",
        slug="b2-boundaries",
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        partial = client.patch(
            f"/api/v1/studio/projects/{project.id}/production-overrides",
            json={"settings_patch": {"resolution": "608x352"}},
        )
        protected = client.patch(
            f"/api/v1/studio/projects/{project.id}/production-overrides",
            json={"settings_patch": {"seed": 42}},
        )

    assert partial.status_code == 422
    assert "not yet supported" in partial.json()["detail"]
    assert protected.status_code == 422
    assert "Protected" in protected.json()["detail"]


def test_template_reference_defaults_preview_is_read_only(app, session):
    project = Project(name="Template preview", slug="template-preview", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)

    with TestClient(app) as client:
        response = client.get(
            f"/api/v1/projects/{project.id}/reference-authority/template-defaults/preview",
            params={"profile_key": "h3_start_voicelock"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["profile_key"] == "h3_start_voicelock"
    assert body["mutated"] is False
    assert body["template_checksum"]


def test_template_reference_defaults_confirmation_creates_managed_version(app, session):
    project = Project(name="Template confirm", slug="template-confirm", settings_json={})
    session.add(project)
    session.commit()
    session.refresh(project)
    source = app.state.settings.resolved_project_root / "template.png"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"test image")

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/template-defaults/confirm",
            json={
                "preset_key": "imported_defaults",
                "display_name": "Imported defaults",
                "entries": [
                    {
                        "key": "identity_a",
                        "source_uri": str(source),
                        "media_type": "IMAGE",
                        "slot_kind": "PICTURE",
                        "slot_index": 1,
                        "role": "CHARACTER_IDENTITY",
                    }
                ],
            },
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["requires_review"] is True
    assert body["is_active"] is False
    assert body["imported"][0]["version"] == 1
