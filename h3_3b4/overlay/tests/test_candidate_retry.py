from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector,
    valid_contract_kwargs,
)
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    RenderJobStatus,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.candidate_retry import (
    CandidateRerollError,
    CandidateRerollRequest,
    FreshV3RewriteRequest,
    InfrastructureRetryRequest,
    prepare_candidate_reroll,
    prepare_candidate_speaker_fix,
    prepare_fresh_v3_rewrite,
    prepare_infrastructure_retry,
    require_fresh_v3_composition_for_rewrite,
)


def test_infrastructure_retry_reuses_failed_seed_and_frozen_authority(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, _canonical, profile, injector, _latent = _fixture(session, tmp_path)
    parent.status = CandidateStatus.FAILED
    failed_job = RenderJob(
        candidate=parent,
        attempt_number=1,
        status=RenderJobStatus.FAILED,
        backend_key=profile.backend_key,
        error_code="COMFYUI_RENDER_FAILED",
    )
    session.add(failed_job)
    session.flush()

    captured: dict[str, object] = {}

    def fake_prepare(_session: Session, _injector: object, request: object, **kwargs: object) -> object:
        captured["request"] = request
        captured["kwargs"] = kwargs
        return SimpleNamespace(candidate=SimpleNamespace(id=uuid.uuid4()), render_job=failed_job, workflow=None)

    import h3_studio.production.candidate_retry as retry_module

    monkeypatch.setattr(retry_module, "prepare_candidate_generation", fake_prepare)
    prepared = prepare_infrastructure_retry(
        session,
        injector,
        InfrastructureRetryRequest(failed_candidate_id=parent.id),
    )

    request = captured["request"]
    assert request.seed == parent.seed
    assert request.parent_candidate_id == parent.id
    assert request.prompt == parent.final_prompt
    assert request.clip_spec_json == parent.clip_spec_json
    assert prepared.render_job.id == failed_job.id
    assert parent.status is CandidateStatus.FAILED
    assert failed_job.status is RenderJobStatus.FAILED


def test_infrastructure_retry_rejects_output_artifacts(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _canonical, profile, injector, _latent = _fixture(session, tmp_path)
    parent.status = CandidateStatus.FAILED
    parent.video_path = "already-rendered.mp4"
    session.add(
        RenderJob(
            candidate=parent,
            attempt_number=1,
            status=RenderJobStatus.FAILED,
            backend_key=profile.backend_key,
        )
    )
    session.flush()
    with pytest.raises(CandidateRerollError, match="output artifacts"):
        prepare_infrastructure_retry(
            session,
            injector,
            InfrastructureRetryRequest(failed_candidate_id=parent.id),
        )


def test_infrastructure_retry_rejects_active_attempt(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _canonical, profile, injector, _latent = _fixture(session, tmp_path)
    parent.status = CandidateStatus.FAILED
    session.add(
        RenderJob(
            candidate=parent,
            attempt_number=1,
            status=RenderJobStatus.RUNNING,
            backend_key=profile.backend_key,
        )
    )
    session.flush()
    with pytest.raises(CandidateRerollError, match="active render attempt"):
        prepare_infrastructure_retry(
            session,
            injector,
            InfrastructureRetryRequest(failed_candidate_id=parent.id),
        )


def _v3_story_packet() -> dict[str, object]:
    return {
        "episode_title": "Fixture Episode",
        "clip_index": 2,
        "act_title": "Act",
        "scene_title": "Scene",
        "beat_title": "Beat",
        "goal": "goal",
        "conflict": "conflict",
        "required_change": "change",
        "valid_speakers": ("a",),
        "canonical_history": ({"clip_index": 1, "actual_ending_state": {"description": "approved"}},),
        "speech_production_envelope": {"effective_new_footage_sec": 8.0},
        "scene_transition_authority": "SAME_SCENE_CONTINUATION",
    }


def _fixture(
    session: Session,
    tmp_path: Path,
) -> tuple[
    Candidate,
    Candidate,
    WorkflowProfile,
    Mock,
    Path,
]:
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.write_bytes(b"canonical-clip-one")

    project = Project(
        name="Reroll",
        slug="reroll-domain",
    )

    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )

    canonical = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        canonical_latent_path=str(canonical_latent),
    )

    clip1.canonical_candidate = canonical

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )

    profile = WorkflowProfile(
        project=project,
        key="h3_continue_voicelock_22_22",
        display_name="Continue 22/22",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.CONTINUE,
        version=3,
        capabilities_json={
            "supports_start": False,
            "supports_continue": True,
            "supports_motion_context": True,
        },
    )

    # T2-H0C: production contract evaluation is unconditional now, so the
    # reroll must inherit real, legitimately-passing evidence from the
    # parent (mirroring the actual `production_contract_input_from_parent`/
    # `quality_gate_json_from_parent` shared helpers reroll now uses) --
    # not a placeholder string/dict that only proves field propagation
    # in isolation.
    parent_ending = {
        "description": "The harbor is calm, evening light fading.",
        "environment_state": {"lighting": "fading evening light"},
        "evidence": {
            "rendered_video_sha256": "v" * 64,
            "final_frame_sha256": "f" * 64,
        },
    }
    parent_kwargs = valid_contract_kwargs(
        workflow_role="CONTINUE", with_dialogue=True, previous_ending=parent_ending,
    )

    parent = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        final_prompt=parent_kwargs["prompt"],
        seed=1001,
        workflow_profile=profile,
        workflow_profile_version=3,
        clip_spec_json=parent_kwargs["clip_spec_json"],
        production_contract_snapshot_json=parent_kwargs["production_contract_json"],
        workflow_snapshot_json={
            "api_prompt": {
                "placeholder": {
                    "class_type": "Test",
                    "inputs": {},
                },
            },
            "metadata": {
                "profile_key": ("h3_continue_voicelock_22_22"),
                "workflow_mode": "CONTINUE",
                "clip_index": 2,
                "previous_clip_index": 1,
                "video_context": 22,
                "audio_context": 22,
                "temporal_contract": {
                    "scene_transition_authority": "SAME_SCENE_CONTINUATION",
                },
                "references": [
                    {
                        "kind": "PICTURE",
                        "slot": 1,
                        "path": ("projects/reroll/subject.png"),
                    },
                    {
                        "kind": "AUDIO",
                        "slot": 1,
                        "path": ("projects/reroll/speaker.wav"),
                    },
                ],
                # T2-H0C: `prepare_candidate_reroll` resolves each
                # reroll `ReferenceInjection`'s `speaker_key`/
                # `is_primary_voice` from THIS separate
                # `reference_snapshot` list (matched by slot_kind/
                # slot_index), not from the simplified `references`
                # list above -- the real, live VOICE_AUTHORITY check
                # needs `speaker_key="a"`/`is_primary_voice=True` here
                # to resolve the active speaker's voice reference.
                "reference_snapshot": [
                    {
                        "slot_kind": "AUDIO",
                        "slot_index": 1,
                        "speaker_key": "a",
                        "is_primary_voice": True,
                        "checksum": "c" * 64,
                        "staging": {
                            "staged_input_path": "projects/reroll/speaker.wav",
                            "destination_checksum": "c" * 64,
                        },
                    },
                ],
            },
        },
        video_context=22,
        audio_context=22,
        prompt_master_version="pm-v1",
        manual_override_json={
            "locked": "keep-this",
        },
        qc_review_json={
            **parent_kwargs["quality_gate_json"],
            "scene_transition_authority": "SAME_SCENE_CONTINUATION",
        },
        rejection_reason="Bad motion",
    )

    session.add(project)
    session.flush()

    injector = mock_workflow_injector(
        workflow_mode="CONTINUE", video_context=22, audio_context=22,
    )

    return (
        parent,
        canonical,
        profile,
        injector,
        canonical_latent,
    )


def test_prepare_reroll_preserves_parent_contract_and_canonical_source(
    session: Session,
    tmp_path: Path,
) -> None:
    (
        parent,
        canonical,
        profile,
        injector,
        canonical_latent,
    ) = _fixture(
        session,
        tmp_path,
    )

    clip = parent.clip
    original_previous_clip_id = clip.previous_canonical_clip_id

    prepared = prepare_candidate_reroll(
        session,
        injector,
        CandidateRerollRequest(
            parent_candidate_id=parent.id,
            seed=2002,
        ),
    )

    reroll = prepared.candidate

    assert reroll.candidate_number == 2
    assert reroll.status is CandidateStatus.PREPARED

    assert reroll.parent_candidate_id == parent.id
    assert reroll.retry_action is RetryAction.REROLL

    assert reroll.final_prompt == parent.final_prompt
    assert reroll.seed == 2002

    assert reroll.workflow_profile_id == parent.workflow_profile_id

    assert reroll.workflow_profile_version == parent.workflow_profile_version == profile.version

    assert reroll.clip_spec_json == parent.clip_spec_json

    assert reroll.video_context == 22
    assert reroll.audio_context == 22

    assert reroll.prompt_master_version == parent.prompt_master_version

    assert reroll.manual_override_json == parent.manual_override_json

    # LF2-R4T-F15-G-P2.2 Stage 3 real bug: quality_gate_json was never
    # carried forward from the parent, so prepare_candidate_generation's
    # strict contract build always saw an empty dict on reroll -- harmless
    # for a simple candidate with no coverage obligations (this fixture),
    # but a real MULTI_TURN_ARC candidate's SPEAKER_VOICE_MOUTH_IDENTITY
    # obligations (and the voice-authority/runtime-parity checks reading
    # the same payload) then had nothing to validate against and failed
    # outright -- discovered via a real GPU reroll attempt. qc_review_json
    # is the exact persisted mirror of the parent's original
    # quality_gate_json.
    # T2-H0C: `prepare_candidate_generation` legitimately recomputes
    # `dialogue_timing_budget` fresh from the (re-resolved) runtime
    # geometry every call -- real behavior, not something a retry should
    # freeze from the parent -- so compare everything the parent actually
    # carried forward and leave that one live-recomputed key out.
    assert {k: v for k, v in reroll.qc_review_json.items() if k != "dialogue_timing_budget"} == {
        k: v for k, v in parent.qc_review_json.items() if k != "dialogue_timing_budget"
    }

    build_request = injector.build.call_args.args[0]

    assert build_request.seed == 2002

    assert build_request.prompt == parent.final_prompt

    assert build_request.previous_canonical_latent == canonical_latent

    assert build_request.previous_clip_index == 1

    # H0D: prefix is namespaced by the Clip's Episode identity (not just
    # clip_index, which is only unique within one Episode) to prevent
    # cross-Episode/cross-Project Candidate artifact collisions.
    episode_ns = clip.episode_id.hex
    assert (
        build_request.output_prefix
        == f"h3_studio/candidates/ep_{episode_ns}/clip_002/candidate_002"
    )

    assert (
        build_request.latent_prefix
        == f"h3_studio/latents/ep_{episode_ns}/clip_002/candidate_002"
    )

    assert [
        (
            item.slot_kind,
            item.slot_index,
            item.input_path,
        )
        for item in build_request.references
    ] == [
        (
            ReferenceSlotKind.PICTURE,
            1,
            "projects/reroll/subject.png",
        ),
        (
            ReferenceSlotKind.AUDIO,
            1,
            "projects/reroll/speaker.wav",
        ),
    ]

    assert clip.previous_canonical_clip_id == original_previous_clip_id == canonical.clip.id

    assert clip.canonical_candidate_id is None

    assert parent.status is CandidateStatus.REJECTED

    assert parent.canonical_video_path is None
    assert parent.canonical_latent_path is None

    assert canonical.status is CandidateStatus.APPROVED


def test_reroll_reuses_frozen_v3_composition_without_recomposing(
    session: Session,
    tmp_path: Path,
) -> None:
    """V3 PRODUCTION READINESS (Sec. 28): a same-semantic reroll must reuse
    the parent's exact frozen V3 composition artifact (all four SHA256s)
    and exact final_prompt bytes -- never call the Composer again. Proven
    two ways: (1) `production/candidate_retry.py` has zero import/call
    path to `planning/prompt_composition_v3.py` at all, so recomposition
    is structurally impossible, not merely untested; (2) the parent's
    `v3_frozen_composition` provenance block round-trips into the reroll's
    `qc_review_json` byte-for-byte, exactly like every other frozen-parent-
    identity field this retry shape reuses (T2-H0C)."""

    (parent, _, _, injector, _) = _fixture(session, tmp_path)

    v3_provenance = {
        "prompt_profile": "H3_TIMELINE_FIRST_HYBRID_REF2VA_V3",
        "temporal_plan_canonical_sha256": "a" * 64,
        "composition_packet_canonical_sha256": "b" * 64,
        "composer_policy_sha256": "c" * 64,
        "raw_prompt_draft_sha256": "d" * 64,
    }
    parent.qc_review_json = {**parent.qc_review_json, "v3_frozen_composition": v3_provenance}
    session.flush()

    prepared = prepare_candidate_reroll(
        session,
        injector,
        CandidateRerollRequest(parent_candidate_id=parent.id, seed=2003),
    )
    reroll = prepared.candidate

    assert reroll.qc_review_json["v3_frozen_composition"] == v3_provenance
    assert reroll.final_prompt == parent.final_prompt
    assert reroll.seed != parent.seed


def test_reroll_preserves_server_owned_scene_transition_authority(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(session, tmp_path)

    prepared = prepare_candidate_reroll(
        session,
        injector,
        CandidateRerollRequest(parent_candidate_id=parent.id, seed=2004),
    )

    temporal_contract = prepared.candidate.workflow_snapshot_json["metadata"]["temporal_contract"]
    assert temporal_contract["scene_transition_authority"] == (
        SceneTransitionMode.SAME_SCENE_CONTINUATION.value
    )


def test_frozen_retry_rejects_conflicting_parent_transition_mirrors(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    parent.qc_review_json["scene_transition_authority"] = "NEW_SCENE_REESTABLISH"
    session.flush()

    with pytest.raises(CandidateRerollError, match="conflicting scene transition"):
        prepare_candidate_reroll(
            session,
            injector,
            CandidateRerollRequest(parent_candidate_id=parent.id, seed=2004),
        )


def test_speaker_fix_uses_qualified_22_5_profile_without_changing_authority(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, _, _ = _fixture(session, tmp_path)
    injector = mock_workflow_injector(
        workflow_mode="CONTINUE", video_context=22, audio_context=5,
    )

    prepared = prepare_candidate_speaker_fix(
        session,
        injector,
        CandidateRerollRequest(parent_candidate_id=parent.id, seed=2005),
    )

    retry = prepared.candidate
    assert retry.retry_action is RetryAction.SPEAKER_FIX_5CTX
    assert retry.final_prompt == parent.final_prompt
    assert retry.clip_spec_json == parent.clip_spec_json
    assert retry.workflow_profile.key == "h3_continue_voicelock_22_5"
    assert retry.video_context == 22
    assert retry.audio_context == 5
    request = injector.build.call_args.args[0]
    assert request.previous_canonical_latent is not None


def test_speaker_fix_cannot_override_new_scene_start(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    parent.qc_review_json["scene_transition_authority"] = "NEW_SCENE_REESTABLISH"
    parent.workflow_snapshot_json["metadata"]["temporal_contract"][
        "scene_transition_authority"
    ] = "NEW_SCENE_REESTABLISH"
    session.flush()

    with pytest.raises(CandidateRerollError, match="Speaker Fix is incompatible"):
        prepare_candidate_speaker_fix(
            session,
            injector,
            CandidateRerollRequest(parent_candidate_id=parent.id, seed=2006),
        )


def test_v3_rewrite_fails_closed_until_a_fresh_composition_is_supplied(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, _, _ = _fixture(session, tmp_path)
    parent.qc_review_json["prompt_profile"] = "h3-timeline-first-hybrid-ref2va-v3"

    with pytest.raises(CandidateRerollError, match="REQUIRES_FRESH_COMPOSITION"):
        require_fresh_v3_composition_for_rewrite(parent)


def test_candidate_retry_module_never_imports_v3_composer(
    session: Session,
    tmp_path: Path,
) -> None:
    """Structural proof (not just a runtime assertion): the reroll/
    SPEAKER_FIX_5CTX retry module has no reference whatsoever to the V3
    Composer/pipeline module, so a frozen-parent-identity retry physically
    cannot invoke the Composer -- REROLL_SAME_PROMPT holds by
    construction, not by convention."""

    import h3_studio.production.candidate_retry as retry_module

    source = Path(retry_module.__file__).read_text(encoding="utf-8")
    assert "prompt_composition_v3" not in source
    assert "PromptComposer" not in source


def test_reroll_requires_new_seed(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(
        session,
        tmp_path,
    )

    with pytest.raises(
        CandidateRerollError,
        match="seed must differ",
    ):
        prepare_candidate_reroll(
            session,
            injector,
            CandidateRerollRequest(
                parent_candidate_id=parent.id,
                seed=parent.seed,
            ),
        )


def test_reroll_rejects_nonterminal_parent(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(
        session,
        tmp_path,
    )

    parent.status = CandidateStatus.REVIEW_PENDING
    parent.clip.status = ClipStatus.REVIEW_PENDING
    session.commit()

    with pytest.raises(
        CandidateRerollError,
        match=("must be REJECTED or FAILED"),
    ):
        prepare_candidate_reroll(
            session,
            injector,
            CandidateRerollRequest(
                parent_candidate_id=parent.id,
                seed=2002,
            ),
        )


def test_reroll_requires_reusable_reference_metadata(
    session: Session,
    tmp_path: Path,
) -> None:
    parent, _, _, injector, _ = _fixture(
        session,
        tmp_path,
    )

    parent.workflow_snapshot_json = {
        "api_prompt": {},
        "metadata": {
            "profile_key": ("h3_continue_voicelock_22_22"),
        },
    }

    session.commit()

    with pytest.raises(
        CandidateRerollError,
        match="no reference metadata",
    ):
        prepare_candidate_reroll(
            session,
            injector,
            CandidateRerollRequest(
                parent_candidate_id=parent.id,
                seed=2002,
            ),
        )


@pytest.mark.asyncio
async def test_fresh_v3_rewrite_recomposes_from_server_authority(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rewrite service reaches the real V3 adapter, rather than editing
    a stored final-prompt string.  Candidate persistence is replaced only at
    the final boundary here; all planning/composition authority is real."""
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    parent.qc_review_json = {
        **parent.qc_review_json,
        "prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
        "story_packet": _v3_story_packet(),
    }
    session.flush()
    original_parent_prompt = parent.final_prompt

    parent_spec = ClipSpec.model_validate(
        {key: value for key, value in parent.clip_spec_json.items() if key in ClipSpec.model_fields}
    )
    rewritten = parent_spec.model_copy(
        update={
            "dialogue_turns": (
                    parent_spec.dialogue_turns[0].model_copy(
                        update={
                            "text": "Come with me now, and we can face the harbor storm together before dark."
                        }
                    ),
            ),
            "first_speaker": "a",
            "last_speaker": "a",
        }
    )

    from h3_studio.production import candidate_retry as retry_module
    from h3_studio.production import reference_authority

    class CountingComposer(FakePromptComposer):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def compose(self, packet, *, repair_errors=()):  # type: ignore[no-untyped-def]
            self.calls += 1
            return await super().compose(packet, repair_errors=repair_errors)

    composer = CountingComposer()
    captured: dict[str, object] = {}
    references = retry_module._references_from_parent(parent)
    preset = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(reference_authority, "resolve_effective_reference_preset", lambda *_a, **_k: preset)
    monkeypatch.setattr(reference_authority, "reference_preset_injections", lambda *_a, **_k: references)
    monkeypatch.setattr(reference_authority, "validate_clip_spec_speaker_authority", lambda *_a, **_k: None)

    def _prepare(_session, _injector, generation_request):  # type: ignore[no-untyped-def]
        captured["request"] = generation_request
        return SimpleNamespace(
            candidate=SimpleNamespace(parent_candidate_id=parent.id),
        )

    monkeypatch.setattr(retry_module, "prepare_candidate_generation", _prepare)
    prepared = await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
                rewritten_spec=rewritten,
                seed=3001,
                composer=composer,
            ),
    )

    assert prepared.candidate.parent_candidate_id == parent.id
    assert composer.calls == 1
    generated = captured["request"]
    assert generated.clip_id == parent.clip_id
    assert generated.retry_action is RetryAction.REWRITE
    assert generated.scene_transition_mode is SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert generated.prompt != parent.final_prompt
    frozen = generated.quality_gate_json["v3_frozen_composition"]
    assert frozen["dialogue_authority_sha256"]
    assert "Come with me now, and we can face the harbor storm together before dark." in generated.prompt
    assert parent.status is CandidateStatus.REJECTED
    assert parent.final_prompt == original_parent_prompt
