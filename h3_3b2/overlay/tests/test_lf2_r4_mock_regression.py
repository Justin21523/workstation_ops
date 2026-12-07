from __future__ import annotations

import hashlib
from unittest.mock import MagicMock

from _valid_contract_fixture import mock_workflow_injector
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    Reference,
    ReferenceBinding,
    ReferencePreset,
    ReferencePresetMember,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    RetryAction,
    WorkflowMode,
)
from h3_studio.planning.quality_gate import validate_clip_quality
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.candidate_approval import approve_candidate
from h3_studio.production.candidate_review import reject_candidate
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.story.packet import build_story_packet_context


def test_lf2_r4_mock_regression_flow(session: Session):
    # 1. 建立測試骨架：Project, Episode 與 Workflow Profiles
    project = Project(
        name="Regression Project",
        slug="regression",
        settings_json={
            "narrative_style": "Slow pace",
            "camera_guidance": "Wide shot",
            "dialogue_guidance": "Low priority",
            "audio_guidance": "Ocean ambient",
        },
    )
    session.add(project)
    session.flush()

    episode = Episode(
        project=project,
        title="Episode 1",
        episode_number=1,
        target_runtime_sec=60,
        bible_json={
            "title": "Episode 1",
            "target_runtime_sec": 60,
            "premise": "Two friends build a ship.",
            "theme": "Friendship",
            "central_question": "Will they succeed?",
            "opening_state": "Dry land",
            "ending_state": "Sailing away",
            "main_plot": {
                "initial_goal": "Build a raft",
                "main_obstacle": "Lack of wood",
                "stakes": "Stuck forever",
                "resolution": "Find driftwood",
            },
            "creative_director_context": {
                "schema_version": "1.0",
                "world": {
                    "physical_rules": "No gravity drift",
                    "world_rules": "Time is linear",
                },
                "directing": {
                    "visual_grammar": "Deep focus color palette",
                },
                "characters": {
                    "luca": {
                        "core_desire": "See the world",
                        "fear": "Alberto is a sea monster",
                        "speech_style": "Hesitant",
                        "known_facts": ["The raft is small"],
                        "unknown_facts": ["Alberto is a sea monster"],
                    }
                },
            },
        },
    )
    session.add(episode)
    session.flush()

    # 建立 Workflow profile
    profile_start = WorkflowProfile(
        project=project,
        key="22/22 (START)",
        display_name="22/22 (START)",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START,
        version=1,
        capabilities_json={"supports_start": True},
    )
    profile_continue = WorkflowProfile(
        project=project,
        key="22/22 (CONTINUE)",
        display_name="22/22 (CONTINUE)",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.CONTINUE,
        version=1,
        capabilities_json={"supports_continue": True},
    )
    session.add_all([profile_start, profile_continue])
    session.flush()

    # 2. 建立 References, Preset 與 Bindings 授權
    ref_pic = Reference(
        project=project,
        key="luca_pic",
        version=1,
        media_type=ReferenceMediaType.IMAGE,
        source_uri="regression/luca.png",
        managed_path="regression/luca.png",
    )
    ref_aud = Reference(
        project=project,
        key="luca_voice",
        version=1,
        media_type=ReferenceMediaType.AUDIO,
        source_uri="regression/luca_voice.wav",
        managed_path="regression/luca_voice.wav",
    )

    session.add_all([ref_pic, ref_aud])
    session.flush()

    # ReferencePreset
    preset = ReferencePreset(
        project=project,
        key="default_preset",
        display_name="Default Preset",
        version=1,
        is_active=True,
        is_locked=True,
    )
    session.add(preset)
    session.flush()

    # Member 關聯
    member_pic = ReferencePresetMember(
        preset=preset, reference_id=ref_pic.id, slot_kind=ReferenceSlotKind.PICTURE, slot_index=1
    )
    member_aud = ReferencePresetMember(
        preset=preset, reference_id=ref_aud.id, slot_kind=ReferenceSlotKind.AUDIO, slot_index=1
    )
    session.add_all([member_pic, member_aud])
    session.flush()

    # Reference Binding
    binding_pic = ReferenceBinding(
        reference_id=ref_pic.id,
        workflow_profile_id=profile_start.id,
        subject_key="S1",
        speaker_key="luca",
        entity_label="Luca",
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        is_active=True,
        is_locked=True,
    )
    binding_aud = ReferenceBinding(
        reference_id=ref_aud.id,
        workflow_profile_id=profile_start.id,
        subject_key="S1",
        speaker_key="luca",
        entity_label="Luca",
        slot_kind=ReferenceSlotKind.AUDIO,
        slot_index=1,
        is_active=True,
        is_locked=True,
    )
    session.add_all([binding_pic, binding_aud])
    session.flush()

    # 3. 測試 build_story_packet_context
    packet_dict = build_story_packet_context(episode, runtime_first_enabled=True)
    # 注入故事秘密記憶
    packet_dict["story_memory"] = {
        "character_knowledge": {"luca": {"unknown": ["Alberto is a sea monster"]}}
    }

    assert packet_dict["episode_title"] == "Episode 1"

    assert packet_dict["workflow_role"] == "START"
    assert "luca" in packet_dict["valid_speakers"]
    assert packet_dict["creative_director_context"]["world"]["physical_rules"] == "No gravity drift"
    assert (
        packet_dict["creative_context_provenance"]["creative_director_context.world"]
        == "WORLD_BIBLE"
    )
    # 測試 Fallback 映射
    assert packet_dict["creative_director_context"]["directing"]["camera_grammar"] == "Wide shot"
    assert (
        packet_dict["creative_context_provenance"][
            "creative_director_context.directing.camera_grammar"
        ]
        == "PROJECT"
    )

    # 4. 測試 Multi-layered quality_gate
    spec_ok = ClipSpec(
        purpose="Introduce Luca",
        story_intent="Luca is packing driftwood.",
        style="Cinematic",
        continuity="Luca is standing near docks.",
        camera="Wide shot panning",
        actions="Luca packs the driftwood.",
        audio="Calm wind blowing",
        ending_state="Luca holds wood on harbor.",
        bindings=(
            SpeakerBinding(
                speaker_key="luca",
                character_label="Luca",
                subject_index=1,
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1, speaker_key="luca", text="The raft is small.", language="English"
            ),
        ),
        first_speaker="luca",
        last_speaker="luca",
    )
    report_ok = validate_clip_quality(spec_ok, StoryPacket.model_validate(packet_dict))
    assert report_ok.passed

    spec_bad_knowledge = ClipSpec(
        purpose="Introduce Luca",
        story_intent="Luca talks about secrets.",
        style="Cinematic",
        continuity="Luca is standing near docks.",
        camera="Wide shot",
        actions="Luca looks sad.",
        audio="Ambient",
        ending_state="Luca stands.",
        bindings=(
            SpeakerBinding(
                speaker_key="luca",
                character_label="Luca",
                subject_index=1,
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1, speaker_key="luca", text="Alberto is a sea monster!", language="English"
            ),
        ),
        first_speaker="luca",
        last_speaker="luca",
    )

    report_bad = validate_clip_quality(spec_bad_knowledge, StoryPacket.model_validate(packet_dict))
    assert not report_bad.passed
    assert any("knowledge boundaries" in err for err in report_bad.hard_errors)

    # 5. 建立 Clip 1 與其 Candidate 1
    clip_1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.REVIEW_PENDING,
        expected_ending_state_json={"location": "harbor"},
        expected_first_speaker="luca",
        expected_last_speaker="luca",
    )
    session.add(clip_1)
    session.flush()

    # T2-H0C: production contract evaluation is unconditional now, so the
    # REROLL below must inherit real, legitimately-passing evidence --
    # including T2-H0A's server-recompile parity, which requires the
    # submitted prompt to be BYTE-IDENTICAL to what the real compiler
    # produces for `spec_ok`'s exact typed inputs.
    from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt

    cand_1_env_temporal = {"time_of_day": "day", "lighting_phase": "daylight"}
    compiled = project_h3_execution_prompt(
        spec_ok,
        speaker_audio_tags={"luca": "<Audio 1>"},
        environment_authority=cand_1_env_temporal,
        workflow_role="START",
        speech_requirement="OPTIONAL",
    )
    cand_1_clip_spec_json = spec_ok.model_dump(mode="json")
    cand_1_clip_spec_json["proposal_sha256"] = "x" * 64
    cand_1_clip_spec_json["compiled_authority_hash"] = "y" * 64
    cand_1_clip_spec_json["planned_ending_state"] = {
        "description": "Luca holds wood on the harbor, calm and resolved.",
        "character_states": {"luca": "standing calmly with driftwood"},
        "environment_state": {"lighting": "harbor daylight"},
        "camera_state": {"framing": "wide shot"},
        "story_state": {"beat": "b"},
        "speaker_boundary": {"active_speaker": None},
    }

    # 構造一個 Candidate
    cand_1 = Candidate(
        clip=clip_1,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        clip_spec_json=cand_1_clip_spec_json,
        final_prompt=compiled.text,
        seed=42,
        workflow_profile_id=profile_start.id,
        workflow_profile_version=1,
        workflow_snapshot_json={
            "metadata": {
                "references": [
                    {"kind": "PICTURE", "slot": 1, "path": "regression/luca.png"},
                    {"kind": "AUDIO", "slot": 1, "path": "regression/luca.wav"},
                ],
                "reference_snapshot": [
                    {
                        "slot_kind": "PICTURE",
                        "slot_index": 1,
                        "speaker_key": "luca",
                    },
                    {
                        "slot_kind": "AUDIO",
                        "slot_index": 1,
                        "speaker_key": "luca",
                        "is_primary_voice": True,
                        "checksum": "c" * 64,
                        "staging": {
                            "staged_input_path": "regression/luca.wav",
                            "destination_checksum": "c" * 64,
                        },
                    },
                ],
            }
        },
        production_contract_snapshot_json={
            "scope": {"act_id": "a", "scene_id": "s", "beat_id": "b"},
            "story_authority": {"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
            "pacing_authority": {
                "status": "PASS", "beat_id": "b", "min_clip_budget": 1,
                "target_clip_budget": 1, "max_clip_budget": 3, "accepted_clip_count": 0,
            },
            "runtime_budget": {"status": "PASS"},
            "previous_canonical_authority": {},
            "actual_ending_authority": {},
            "environment_authority": {
                "current_temporal_state": {"time_of_day": "day", "lighting_phase": "daylight"},
            },
            "speech_contract": {
                "mode": "DIALOGUE",
                "dialogue_turns": ({"speaker_key": "luca", "text": "The raft is small."},),
                "active_speakers": ("luca",),
            },
        },
        qc_review_json={
            "passed": True,
            "stages": {"CLIP_PURPOSE": {"status": "PASS", "issues": []}},
            "provenance": packet_dict["creative_context_provenance"],
            "h3_execution_prompt": compiled.model_dump(mode="json"),
            "h3_execution_prompt_sha256": compiled.sha256,
            "speaker_audio_tags": {"luca": "<Audio 1>"},
            "speech_requirement": "OPTIONAL",
            "prompt_sha256": hashlib.sha256(
                compiled.text.strip().encode("utf-8")
            ).hexdigest(),
        },
    )

    session.add(cand_1)
    session.flush()

    # 模擬 REROLL 決策
    reject_candidate(session, cand_1.id, reason="Identity Drift", review_notes="face looks weird")
    cand_1.rejection_reason = "Identity Drift"
    cand_1.review_notes = "face looks weird"
    cand_1.retry_action = RetryAction.REROLL
    session.commit()

    # 驗證 REROLL 建立的新 candidate
    from h3_studio.production.candidate_retry import (
        CandidateRerollRequest,
        prepare_candidate_reroll,
    )

    mock_injector = mock_workflow_injector(workflow_mode="START")

    reroll_req = CandidateRerollRequest(parent_candidate_id=cand_1.id, seed=12345)
    prepared_reroll = prepare_candidate_reroll(session, mock_injector, reroll_req)

    assert prepared_reroll.candidate.parent_candidate_id == cand_1.id
    assert prepared_reroll.candidate.retry_action == RetryAction.REROLL
    assert prepared_reroll.candidate.seed == 12345
    assert prepared_reroll.candidate.clip_spec_json == cand_1.clip_spec_json

    # 6. 模擬 Approve 與 Canonical Promotion
    from h3_studio.production.candidate_approval import CandidateApprovalObservation

    actual_ending = {
        "location": "harbor",
        "character_states": {
            "luca": {
                "position": "left",
                "pose": "standing",
                "facing": "forward",
                "expression": "smiling",
                "mouth_state": "closed",
                "gaze": "camera",
            }
        },
        "camera": {"shot": "wide", "movement": "static", "final_framing": "medium"},
        "continuity_notes": "wood piled on the dock",
        "story_state": "ready to sail",
    }

    prepared_reroll.candidate.status = CandidateStatus.REVIEW_PENDING
    prepared_reroll.candidate.video_path = "regression/cand_1.mp4"
    prepared_reroll.candidate.latent_path = "regression/cand_1.latent"
    clip_1.status = ClipStatus.REVIEW_PENDING
    session.flush()

    mock_storage = MagicMock()
    mock_storage.resolve_candidate_artifact.side_effect = lambda path: Path(path)

    from pathlib import Path

    from h3_studio.production.canonical_storage import CanonicalArtifact

    video_receipt = CanonicalArtifact(
        source_path=Path("regression/cand_1.mp4"),
        canonical_path=Path("regression/promoted.mp4"),
        size_bytes=100,
        sha256="123",
        created=True,
    )
    latent_receipt = CanonicalArtifact(
        source_path=Path("regression/cand_1.latent"),
        canonical_path=Path("regression/promoted.latent"),
        size_bytes=100,
        sha256="456",
        created=True,
    )

    mock_storage.promote_video.return_value = video_receipt
    mock_storage.promote_latent.return_value = latent_receipt

    obs = CandidateApprovalObservation(
        actual_ending_state=actual_ending,
        actual_first_speaker="luca",
        actual_last_speaker="luca",
    )

    approve_candidate(
        session,
        mock_storage,
        prepared_reroll.candidate.id,
        observation=obs,
    )
    session.commit()

    # 驗證 Clip 1 狀態已轉移且設為 canonical
    assert clip_1.status == ClipStatus.ACCEPTED

    assert clip_1.canonical_candidate_id == prepared_reroll.candidate.id
    assert clip_1.actual_ending_state_json == actual_ending

    # 7. 驗證 Clip 2 規劃時的延續性來源 (CONTINUE)
    clip_2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip_id=clip_1.id,
    )
    session.add(clip_2)
    session.flush()

    from h3_studio.domain.invariants import resolve_continuation_source

    point = resolve_continuation_source(session, clip_2)
    assert point.id == prepared_reroll.candidate.id
    assert point.clip.actual_ending_state_json == actual_ending
