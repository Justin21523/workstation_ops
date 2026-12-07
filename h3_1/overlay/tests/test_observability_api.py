from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.db.session import create_database_engine
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def _create_test_app(settings):
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    return create_app(settings, startup_recovery=no_recovery), engine


def _build_test_candidate(
    session: Session,
    *,
    clip_index: int = 1,
    candidate_number: int = 1,
    status: CandidateStatus = CandidateStatus.APPROVED,
    is_canonical: bool = True,
    transition_mode: str = "CONTINUE_ESTABLISH",
) -> Candidate:
    project = Project(
        name=f"Observability Test Project {uuid.uuid4().hex[:6]}",
        slug=f"obs-test-{uuid.uuid4().hex[:6]}",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode 1",
    )
    clip = Clip(
        episode=episode,
        clip_index=clip_index,
        status=ClipStatus.ACCEPTED if status == CandidateStatus.APPROVED else ClipStatus.PLANNED,
        purpose="Luca discovers an old key in the dusty attic.",
    )
    prompt_text = (
        "subject_definitions:\nSubject 1: Luca, age 20, brown hair, brown leather jacket.\n\n"
        "summary:\nLuca discovers an old brass key in the attic.\n\n"
        "retention_analysis:\nRetaining attic setting and posture from previous shot.\n\n"
        "detailed_description:\nMedium close-up, camera gently moves in. Luca lifts the tarnished key. Luca says: 'What does this unlock?'\n\n"
        "overall_soundscape:\nSoft wind outside, floor creaks.\n\n"
        "non_diegetic_music:\nSubtle suspense strings."
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=candidate_number,
        status=status,
        seed=424242,
        final_prompt=prompt_text,
        clip_spec_json={
            "purpose": "Luca discovers an old key in the dusty attic.",
            "story_intent": "Reveal the mysterious heirloom.",
            "style": "Cinematic realism, warm interior lighting",
            "camera": "Medium close-up, slow push-in",
            "actions": "Luca lifts the brass key and examines the engravings.",
            "continuity": "Consistent with previous shot attic entrance.",
            "audio": "Faint wind outside, creaking floorboards.",
            "ending_state": "Luca holding key up to dusty light beam.",
            "is_silent": False,
            "bindings": [
                {"speaker_key": "luca", "subject_index": 1, "character_label": "Luca"}
            ],
            "dialogue_turns": [
                {"order": 1, "speaker_key": "luca", "text": "What does this unlock?", "language": "en"}
            ],
            "compiler_version": "h3_v3_unified",
        },
        production_contract_snapshot_json={
            "obligations": {
                f"OBL-{i:02d}": {"met": True, "status": "MET", "note": f"Verified obligation {i}"}
                for i in range(1, 34)
            },
            "audit_passed": True,
            "blocking_count": 0,
        },
        workflow_snapshot_json={
            "workflow_meta": {
                "profile_key": "standard_continue_profile",
                "workflow_role": "continue_role",
                "workflow_mode": "profile_driven",
                "template_filename": "continue_workflow.json",
                "template_sha256": "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890",
                "scene_transition_mode": transition_mode,
                "previous_latent_path": "/storage/latents/clip_000_cand_001.safetensors" if "CONTINUE" in transition_mode else None,
                "has_latent_load": "CONTINUE" in transition_mode,
                "reference_staging": {
                    "slot_1": "/storage/refs/luca_front.png",
                },
                "speaker_mappings": [
                    {"speaker_key": "luca", "slot": 1}
                ],
                "raw_api_prompt": {
                    "3": {"class_type": "KSampler", "inputs": {"seed": 424242, "auth_token": "SUPER_SECRET_TOKEN"}},
                    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "Subject 1 is Luca"}},
                },
            }
        },
        qc_review_json={
            "passed": True,
            "overall_status": "PASSED",
            "warnings": [],
            "continuity_frames": {
                "first_frame": "/storage/qc/c1_first.jpg",
                "last_frame": "/storage/qc/c1_last.jpg",
            },
            "final_frame_sha256": "ffff0000111122223333444455556666777788889999aaaabbbbccccddddeeee",
            "asr_result": {
                "transcript": "What does this unlock?",
                "match": True,
            },
        },
    )

    session.add(project)
    session.flush()

    if is_canonical:
        clip.canonical_candidate_id = candidate.id
        session.flush()

    render_job = RenderJob(
        candidate=candidate,
        backend_key="comfyui",
        status=RenderJobStatus.SUCCEEDED,
        external_job_id="job-12345",
        progress=1.0,
        output_metadata_json={"render_duration_sec": 12.5},
    )
    session.add(render_job)
    session.commit()
    return candidate


def test_get_candidate_observability_full_structure(settings):
    app, engine = _create_test_app(settings)
    with app.state.session_factory() as session:
        candidate = _build_test_candidate(session, transition_mode="CONTINUE_ESTABLISH")
        candidate_id = str(candidate.id)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/observability/candidates/{candidate_id}")
        assert res.status_code == 200, res.text
        data = res.json()

        # Core candidate identifiers
        assert data["candidate_id"] == candidate_id
        assert data["clip_index"] == 1
        assert data["candidate_number"] == 1
        assert data["status"] == "APPROVED"
        assert data["is_canonical"] is True
        assert data["seed"] == 424242

        # 17 Authority Trace Nodes
        trace = data["trace"]
        assert len(trace) == 17
        node_names = [n["name"] for n in trace]
        assert "Project Scope & Setting" in node_names
        assert "Episode Bible & Premise" in node_names
        assert "Dramatic Structure (Act / Scene)" in node_names
        assert "Beat Objective & Pacing Authority" in node_names
        assert "Canonical Predecessor Continuity" in node_names
        assert "StoryPacket Context Assembly" in node_names
        assert "Qwen Local LLM Planning & Dialogue" in node_names
        assert "Validated ClipSpec & Provenance" in node_names
        assert "Deterministic Quality & Contract Gate" in node_names
        assert "PromptMaster 6-Section Synthesis" in node_names
        assert "Reference & Speaker Voice Authority" in node_names
        assert "Workflow & Profile Selection" in node_names
        assert "Offline WorkflowInjector Staging" in node_names
        assert "ComfyUI RenderJob Dispatch" in node_names
        assert "Post-Render QC & Evidence Extraction" in node_names
        assert "Authoritative Review Decision" in node_names
        assert "Canonical Asset Promotion" in node_names

        for node in trace:
            assert "id" in node
            assert "authority_type" in node
            assert node["authority_type"] in [
                "AUTHORED",
                "LLM_PROPOSED",
                "DETERMINISTIC",
                "RUNTIME_INJECTED",
                "HUMAN_CONFIRMED",
                "CANONICAL",
            ]
            assert "status" in node
            assert "summary" in node

        # LLM Inspector & Telemetry
        llm = data["llm"]
        assert llm["provider"] in ("local", "llama_cpp")
        assert "Qwen" in llm["model"]
        assert llm["telemetry_recorded"] is False
        assert any("not recorded" in note.lower() for note in llm["telemetry_notes"])
        assert llm["clip_spec"]["purpose"] == "Luca discovers an old key in the dusty attic."

        # Prompt 6 Groups
        prompt = data["prompt"]
        assert "final_prompt" in prompt
        assert len(prompt["six_groups"]) == 6
        group_ids = [g["group_id"] for g in prompt["six_groups"]]
        assert group_ids == [
            "subject_definitions",
            "summary",
            "retention_analysis",
            "detailed_description",
            "dialogue_authority",
            "soundscape",
        ]
        assert "Subject 1: Luca" in prompt["six_groups"][0]["text"]

        # Semantic Coverage (33 obligations)
        cov = data["semantic_coverage"]
        assert len(cov["obligations"]) == 33
        assert cov["audit_passed"] is True
        assert cov["blocking_count"] == 0

        # ComfyUI Execution
        comfy = data["comfyui"]
        assert comfy["scene_transition_mode"] == "CONTINUE_ESTABLISH"
        assert comfy["has_latent_load"] is True
        assert comfy["previous_latent_path"] == "/storage/latents/clip_000_cand_001.safetensors"
        assert comfy["external_job_id"] == "job-12345"

        # Secret redaction check
        raw_prompt = comfy["raw_api_prompt"]
        assert raw_prompt["3"]["inputs"]["auth_token"] == "[REDACTED]"

        # QC Pass
        qc = data["qc"]
        assert qc["overall_status"] == "PASSED"
        assert qc["passed"] is True
        assert qc["speech_status"] == "MATCH"
        assert qc["final_frame_sha256"] is not None

    engine.dispose()


def test_get_candidate_observability_404(settings):
    app, engine = _create_test_app(settings)
    with TestClient(app) as client:
        res = client.get(f"/api/v1/observability/candidates/{uuid.uuid4()}")
        assert res.status_code == 404
        assert "candidate does not exist" in res.json()["detail"]
    engine.dispose()


def test_candidate_prompt_diff_same_clip(settings):
    app, engine = _create_test_app(settings)
    with app.state.session_factory() as session:
        cand1 = _build_test_candidate(session, clip_index=1, candidate_number=1)
        # Create second candidate in same clip
        cand2 = Candidate(
            clip=cand1.clip,
            candidate_number=2,
            status=CandidateStatus.REJECTED,
            seed=424243,
            clip_spec_json={
                "purpose": "Luca discovers a rusted dagger in the attic.",
                "actions": "Luca lifts the dagger carefully.",
            },
            final_prompt="Subject 1 is Luca. Medium close-up. Luca discovers a rusted dagger in the attic.",
        )
        session.add(cand2)
        session.commit()
        cand1_id = str(cand1.id)
        cand2_id = str(cand2.id)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/observability/candidates/{cand1_id}/prompt-diff?compare_to={cand2_id}")
        assert res.status_code == 200, res.text
        diff = res.json()

        assert diff["base_candidate_id"] == cand1_id
        assert diff["compare_candidate_id"] == cand2_id
        assert diff["is_cross_clip"] is False
        assert diff["base_clip_index"] == 1
        assert diff["compare_clip_index"] == 1

        # Line diff has chunks
        assert len(diff["line_diff"]) > 0
        diff_types = {c["type"] for c in diff["line_diff"]}
        assert "added" in diff_types or "removed" in diff_types

        # Field changes detected
        fields = [fc["field"] for fc in diff["field_changes"]]
        assert "purpose" in fields
        assert "actions" in fields

    engine.dispose()


def test_candidate_prompt_diff_cross_clip(settings):
    app, engine = _create_test_app(settings)
    with app.state.session_factory() as session:
        cand1 = _build_test_candidate(session, clip_index=1, candidate_number=1)
        # Build second candidate in a different clip
        clip2 = Clip(
            episode=cand1.clip.episode,
            clip_index=2,
            status=ClipStatus.PLANNED,
            purpose="Luca walks down the attic stairs.",
        )
        cand2 = Candidate(
            clip=clip2,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            final_prompt="Luca walks down the wooden attic stairs into the dim hallway.",
            clip_spec_json={},
        )
        session.add(clip2)
        session.add(cand2)
        session.commit()
        cand1_id = str(cand1.id)
        cand2_id = str(cand2.id)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/observability/candidates/{cand1_id}/prompt-diff?compare_to={cand2_id}")
        assert res.status_code == 200, res.text
        diff = res.json()

        assert diff["is_cross_clip"] is True
        assert diff["base_clip_index"] == 1
        assert diff["compare_clip_index"] == 2

    engine.dispose()


def test_observability_endpoints_are_readonly(settings):
    app, engine = _create_test_app(settings)
    with app.state.session_factory() as session:
        cand = _build_test_candidate(session)
        cand_id = str(cand.id)
        created_at_before = cand.created_at

    with TestClient(app) as client:
        # Call multiple times
        client.get(f"/api/v1/observability/candidates/{cand_id}")
        client.get(f"/api/v1/observability/candidates/{cand_id}")

    with app.state.session_factory() as session:
        cand_after = session.get(Candidate, cand.id)
        assert cand_after.created_at == created_at_before
        assert cand_after.status == CandidateStatus.APPROVED

    engine.dispose()
