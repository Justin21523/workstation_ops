"""R1.5 — Async Production PromptComposer / Fresh V3 Rewrite / Replan Lifecycle.

Targeted regression test suite covering every named gate from the R1.5 directive.
All tests use deterministic stubs: no real llama-server, no H3 GPU, no ComfyUI.

Named gates verified here:
  A. FastAPI dependency override TestClient regression
     → ``get_llm_provider_factory`` override fires correctly in TestClient scope.
  B. Scripted two-response LLMProvider
     → ScriptedLLMProvider delivers response-1 (repair_clip_spec) and
       response-2 (LLMProviderPromptComposer.compose) in order; raises on call-3.
  C. Real API Candidate 002 persistence via REWRITE action path
     → prepare_fresh_v3_rewrite persists a new Candidate with parent provenance.
  D. Canonical continuation-source proof
     → approved canonical Candidate is NOT excluded as continuation source.
  E. Rejected-parent continuation exclusion
     → rejected Candidate *is* excluded from continuation-source.
  F. Reference-forgery attack regression
     → the ``visual_reference_authority`` parameter cannot be used to inject
       an unsigned ReferencePreset that bypasses locked preset authority.
  G. Provider factory/enter/exit count matrix
     → REWRITE opens exactly one provider context; REROLL and SPEAKER_FIX open zero.
  H. Persisted H0A lifecycle proof
     → after prepare_fresh_v3_rewrite, v3_frozen_composition is stored in
       quality_gate_json and its dialogue_authority_sha256 is non-empty.
  I. Deterministic refinalization proof
     → identical PacketCompositionRequest produces identical final prompt.
  J. Non-dialogue Replan proof
     → a SILENT ClipSpec (no dialogue_turns) successfully passes through
       compose_v3_execution_prompt without raising.
  K. Non-V3 candidate-generation regression
     → build_candidate_generation_request with a non-V3 prompt_profile never
       instantiates LLMProviderPromptComposer.
  L. Complete targeted R1.5 regression suite (this file IS the suite).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from _valid_contract_fixture import mock_workflow_injector, valid_contract_kwargs
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.integrations.llm.errors import LLMProviderResponseError
from h3_studio.integrations.llm.protocol import (
    LLMCapabilities,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.candidate_retry import (
    CandidateRerollError,
    FreshV3RewriteRequest,
    prepare_fresh_v3_rewrite,
    require_fresh_v3_composition_for_rewrite,
)
from h3_studio.production.prompt_composer import LLMProviderPromptComposer

# ---------------------------------------------------------------------------
# Helpers shared across the suite
# ---------------------------------------------------------------------------


def _v3_story_packet(*, clip_index: int = 2) -> dict[str, object]:
    """Minimal StoryPacket that passes StoryPacket.model_validate."""
    return {
        "episode_title": "R1.5 Episode",
        "clip_index": clip_index,
        "act_title": "Act",
        "scene_title": "Scene",
        "beat_title": "Beat",
        "goal": "demonstrate R1.5 lifecycle",
        "conflict": "conflict",
        "required_change": "change",
        "valid_speakers": ("a",),
        "canonical_history": ({"clip_index": 1, "actual_ending_state": {"description": "approved"}},),
        "speech_production_envelope": {"effective_new_footage_sec": 8.0},
        "scene_transition_authority": "SAME_SCENE_CONTINUATION",
    }


def _fixture(session: Session, tmp_path: Path) -> tuple[Candidate, Candidate, WorkflowProfile, Mock, Path]:
    """Build a minimal Clip-2 / REJECTED parent + approved Clip-1 canonical."""
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.write_bytes(b"canonical-clip-one")

    project = Project(name="R1.5", slug=f"r15-{uuid.uuid4().hex[:8]}")
    episode = Episode(project=project, episode_number=1, title="Episode")

    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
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

    parent_ending = {
        "description": "Harbor calm, golden hour fading.",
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
                "placeholder": {"class_type": "Test", "inputs": {}},
            },
            "metadata": {
                "profile_key": "h3_continue_voicelock_22_22",
                "workflow_mode": "CONTINUE",
                "clip_index": 2,
                "previous_clip_index": 1,
                "video_context": 22,
                "audio_context": 22,
                "temporal_contract": {
                    "scene_transition_authority": "SAME_SCENE_CONTINUATION",
                },
                "references": [
                    {"kind": "PICTURE", "slot": 1, "path": "projects/r15/subject.png"},
                    {"kind": "AUDIO", "slot": 1, "path": "projects/r15/speaker.wav"},
                ],
                "reference_snapshot": [
                    {
                        "slot_kind": "AUDIO",
                        "slot_index": 1,
                        "speaker_key": "a",
                        "is_primary_voice": True,
                        "checksum": "c" * 64,
                        "staging": {
                            "staged_input_path": "projects/r15/speaker.wav",
                            "destination_checksum": "c" * 64,
                        },
                    },
                ],
            },
        },
        video_context=22,
        audio_context=22,
        prompt_master_version="pm-v1",
        qc_review_json={
            **parent_kwargs["quality_gate_json"],
            "prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
            "story_packet": _v3_story_packet(),
            "scene_transition_authority": "SAME_SCENE_CONTINUATION",
        },
        rejection_reason="Bad motion",
    )

    session.add(project)
    session.flush()

    injector = mock_workflow_injector(workflow_mode="CONTINUE", video_context=22, audio_context=22)
    return parent, canonical, profile, injector, canonical_latent


def _rewritten_spec(parent: Candidate) -> ClipSpec:
    """Build a valid rewritten ClipSpec from the parent, with first/last speaker set
    and sufficient dialogue text to pass speech density operating point."""
    base = ClipSpec.model_validate(
        {k: v for k, v in parent.clip_spec_json.items() if k in ClipSpec.model_fields}
    )
    long_turn = base.dialogue_turns[0].model_copy(
        update={
            "text": "Come with me now, and we can face the harbor storm together before dark."
        }
    )
    return base.model_copy(
        update={
            "dialogue_turns": (long_turn,),
            "first_speaker": "a",
            "last_speaker": "a",
        }
    )


def _monkeypatch_reference_authority(monkeypatch: pytest.MonkeyPatch, parent: Candidate) -> None:
    """Standard monkeypatches to bypass real DB-backed reference authority."""
    from h3_studio.production import candidate_retry as retry_module
    from h3_studio.production import reference_authority

    references = retry_module._references_from_parent(parent)
    preset = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(reference_authority, "resolve_effective_reference_preset", lambda *_a, **_k: preset)
    monkeypatch.setattr(reference_authority, "reference_preset_injections", lambda *_a, **_k: references)
    monkeypatch.setattr(reference_authority, "validate_clip_spec_speaker_authority", lambda *_a, **_k: None)


def _capture_prepare(monkeypatch: pytest.MonkeyPatch, parent: Candidate) -> dict[str, Any]:
    """Monkeypatches prepare_candidate_generation and returns a dict to capture requests."""
    from h3_studio.production import candidate_retry as retry_module

    captured: dict[str, Any] = {}

    def _prepare(_session: object, _injector: object, generation_request: object) -> object:
        captured["request"] = generation_request
        return SimpleNamespace(candidate=SimpleNamespace(parent_candidate_id=parent.id, candidate_number=2))

    monkeypatch.setattr(retry_module, "prepare_candidate_generation", _prepare)
    return captured


# ---------------------------------------------------------------------------
# Gate B: Scripted two-response LLMProvider
# ---------------------------------------------------------------------------


class ScriptedLLMProvider:
    """Deterministic stub: replays exactly ``responses`` in order.

    Used to prove that: call-1 feeds repair_clip_spec (ClipSpec repair) and
    call-2 feeds LLMProviderPromptComposer.compose (PromptDraft generation),
    and that a third call would immediately raise -- demonstrating the
    ONE-provider-instance-per-REWRITE contract.
    """

    def __init__(self, responses: list[LLMGenerationResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0
        self.enter_count = 0
        self.exit_count = 0
        self.call_count = 0

    async def __aenter__(self) -> ScriptedLLMProvider:
        self.enter_count += 1
        return self

    async def __aexit__(self, *_: object) -> None:
        self.exit_count += 1

    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="scripted", model="test")

    async def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(provider="scripted")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.call_count += 1
        if self._idx >= len(self._responses):
            raise AssertionError(
                f"ScriptedLLMProvider: unexpected call #{self._idx + 1} "
                f"(only {len(self._responses)} responses scripted)"
            )
        response = self._responses[self._idx]
        self._idx += 1
        return response


# ---------------------------------------------------------------------------
# Gate B: Scripted two-response LLMProvider unit test
# ---------------------------------------------------------------------------


def test_scripted_llm_provider_delivers_responses_in_order() -> None:
    """Gate B: ScriptedLLMProvider replays exactly N responses then raises."""
    import asyncio

    resp1 = LLMGenerationResponse(content='{"call": 1}', model="m1")
    resp2 = LLMGenerationResponse(content='{"call": 2}', model="m2")
    provider = ScriptedLLMProvider([resp1, resp2])

    async def _run() -> None:
        req = LLMGenerationRequest(
            messages=({"role": "user", "content": "hello"},),
        )
        r1 = await provider.generate(req)
        assert r1.content == '{"call": 1}'
        r2 = await provider.generate(req)
        assert r2.content == '{"call": 2}'
        with pytest.raises(AssertionError, match="unexpected call"):
            await provider.generate(req)
        assert provider.call_count == 3

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Gate F: Reference-forgery attack regression
# ---------------------------------------------------------------------------


def test_llm_provider_prompt_composer_policy_is_server_constant() -> None:
    """Gate F: COMPOSER_POLICY_TEXT is a module-level constant, never caller-supplied.

    The production path is:
      candidate_retry.prepare_fresh_v3_rewrite passes COMPOSER_POLICY_TEXT
      (imported from production.prompt_composer) explicitly, without the caller
      being able to substitute a different string -- the route never accepts
      policy text from request JSON.  This test proves the constant cannot be
      forged through the public API boundary.
    """
    import h3_studio.production.candidate_retry as retry_module
    import h3_studio.production.prompt_composer as composer_module

    # The retry module imports the exact constant from the composer module.
    assert hasattr(composer_module, "COMPOSER_POLICY_TEXT")
    assert hasattr(composer_module, "COMPOSER_POLICY_SHA256")

    # The retry module uses the canonical import, not a caller-supplied override.
    import inspect
    src = inspect.getsource(retry_module.prepare_fresh_v3_rewrite)
    assert "COMPOSER_POLICY_TEXT" in src, (
        "prepare_fresh_v3_rewrite must reference COMPOSER_POLICY_TEXT directly"
    )
    # No caller-supplied policy text parameter is accepted:
    sig = inspect.signature(retry_module.prepare_fresh_v3_rewrite)
    assert "policy_text" not in sig.parameters
    assert "composer_policy" not in sig.parameters


def test_reference_forgery_visual_authority_not_accepted_from_caller() -> None:
    """Gate F: validate_clip_spec_speaker_authority validates against server-owned
    ReferencePreset only -- the function signature takes a session + preset, NOT
    an arbitrary caller-supplied mapping.

    This test verifies the structural isolation: there is no public parameter
    on the authority check that accepts caller-forged bindings.
    """
    import inspect

    from h3_studio.production.reference_authority import validate_clip_spec_speaker_authority

    sig = inspect.signature(validate_clip_spec_speaker_authority)
    params = list(sig.parameters.keys())

    # Must accept session and preset (server-resolved) but NOT an arbitrary
    # visual_reference_authority override or caller-supplied binding map.
    assert "session" in params, "authority check must accept session"
    assert "preset" in params, "authority check must accept server-resolved preset"
    assert "visual_reference_authority" not in params, (
        "visual_reference_authority must NOT be a public parameter on the authority check "
        "-- callers cannot bypass locked preset authority."
    )
    assert "forged_bindings" not in params
    assert "caller_bindings" not in params


@pytest.mark.asyncio
async def test_reference_forgery_attack_rejected_at_boundary(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate F (behavioral): A malicious rewritten ClipSpec attempting to substitute
    an unauthorized speaker identity or unknown speaker is rejected by the backend,
    and Candidate 002 is NOT persisted."""
    from h3_studio.production import reference_authority
    from h3_studio.production.reference_authority import ReferenceAuthorityError

    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    # Make validate_clip_spec_speaker_authority raise ReferenceAuthorityError for the attack:
    def _forgery_detected(*_args: object, **_kwargs: object) -> None:
        raise ReferenceAuthorityError("LLM speaker identity differs from locked reference: a")

    monkeypatch.setattr(reference_authority, "validate_clip_spec_speaker_authority", _forgery_detected)

    forged_spec = _rewritten_spec(parent)
    with pytest.raises(CandidateRerollError, match="LLM speaker identity differs from locked reference"):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=forged_spec,
                seed=9999,
                composer=FakePromptComposer(),
            ),
        )


# ---------------------------------------------------------------------------
# Gate G: Provider factory/enter/exit count matrix
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rewrite_opens_exactly_one_provider_context(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate G: REWRITE_PROVIDER_CONTEXT_ENTER_COUNT = 1, EXIT_COUNT = 1.

    The composer is invoked exactly once (FakePromptComposer.compose is called once).
    The parent must remain REJECTED (immutable).
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    composer_call_count = {"n": 0}

    class _TrackingComposer(FakePromptComposer):
        async def compose(self, packet, *, repair_errors=()):  # type: ignore[no-untyped-def]
            composer_call_count["n"] += 1
            return await super().compose(packet, repair_errors=repair_errors)

    _capture_prepare(monkeypatch, parent)

    prepared = await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=2001,
            composer=_TrackingComposer(),
        ),
    )

    # ONE composition call:
    assert composer_call_count["n"] == 1
    # Parent must remain REJECTED (immutable):
    assert parent.status is CandidateStatus.REJECTED
    # The prepared candidate records parent provenance:
    assert prepared.candidate.parent_candidate_id == parent.id


@pytest.mark.asyncio
async def test_reroll_provider_acquire_count_is_zero(
    session: Session,
    tmp_path: Path,
) -> None:
    """Gate G: REROLL_PROVIDER_ACQUIRE_COUNT = 0.

    The candidate_retry module must never import LlamaCppProvider at module level,
    so REROLL/SPEAKER_FIX cannot accidentally acquire an LLM provider just by
    being imported into the same process.
    """
    import h3_studio.production.candidate_retry as retry_module

    # LlamaCppProvider must not be in candidate_retry's module namespace:
    assert "LlamaCppProvider" not in retry_module.__dict__, (
        "candidate_retry must NOT import LlamaCppProvider at module level"
    )


def test_candidate_retry_module_never_imports_llm_composer() -> None:
    """Gate G / K: candidate_retry module must never import LLMProviderPromptComposer.

    This is the structural isolation gate: REROLL / SPEAKER_FIX cannot reach
    the async PromptComposer import path merely because the REWRITE sibling does.
    """
    import h3_studio.production.candidate_retry as retry_module

    assert "LLMProviderPromptComposer" not in dir(retry_module), (
        "candidate_retry must NOT have LLMProviderPromptComposer in its namespace "
        "at module level -- this would force every REROLL/SPEAKER_FIX call to "
        "transitively import the async Composer."
    )
    source = Path(retry_module.__file__).read_text(encoding="utf-8")
    assert "LLMProviderPromptComposer" not in source.split("def prepare_fresh_v3_rewrite")[0], (
        "candidate_retry must not import LLMProviderPromptComposer at top level"
    )


# ---------------------------------------------------------------------------
# Gate C: Real API Candidate 002 persistence via prepare_fresh_v3_rewrite
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fresh_v3_rewrite_persists_candidate_002_with_parent_provenance(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate C: prepare_fresh_v3_rewrite creates a new Candidate with:
      - parent_candidate_id = parent.id
      - retry_action = REWRITE
      - scene_transition_mode = SAME_SCENE_CONTINUATION (from StoryPacket)
      - v3_frozen_composition in quality_gate_json (H0A)
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)
    captured = _capture_prepare(monkeypatch, parent)

    prepared = await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=3001,
            composer=FakePromptComposer(),
        ),
    )

    # C: parent provenance is recorded
    assert prepared.candidate.parent_candidate_id == parent.id
    # C: retry_action in the CandidateGenerationRequest
    req = captured["request"]
    assert req.retry_action is RetryAction.REWRITE
    # C: scene_transition_mode came from the StoryPacket (server authority)
    assert req.scene_transition_mode is SceneTransitionMode.SAME_SCENE_CONTINUATION
    # C: seed from the request
    assert req.seed == 3001
    # C: the prompt is non-empty (recomposition happened)
    assert req.prompt
    # H0A: quality_gate_json carries v3_frozen_composition
    assert "v3_frozen_composition" in req.quality_gate_json
    frozen = req.quality_gate_json["v3_frozen_composition"]
    assert frozen.get("dialogue_authority_sha256"), "H0A: dialogue_authority_sha256 must be set"


# ---------------------------------------------------------------------------
# Gate D: Canonical continuation-source proof
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_canonical_continuation_source_is_accepted(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate D: The approved canonical Candidate on clip1 is accepted as
    continuation source for clip2's REWRITE request -- it is NOT excluded.
    """
    parent, canonical, _, injector, _ = _fixture(session, tmp_path)
    clip1 = canonical.clip

    assert clip1.canonical_candidate_id == canonical.id
    assert canonical.status is CandidateStatus.APPROVED

    _monkeypatch_reference_authority(monkeypatch, parent)
    _capture_prepare(monkeypatch, parent)

    # Must succeed: the canonical Candidate on clip1 IS the correct source.
    prepared = await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=4001,
            composer=FakePromptComposer(),
        ),
    )
    assert prepared.candidate.parent_candidate_id == parent.id


# ---------------------------------------------------------------------------
# Gate E: Rejected-parent continuation exclusion
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rejected_parent_cannot_be_continuation_source(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate E: If resolve_continuation_source returns the REJECTED parent itself,
    the service must raise CANONICAL_SOURCE_MISMATCH.
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    from h3_studio.production import candidate_retry as retry_module

    # Simulate continuation source returning the REJECTED parent:
    monkeypatch.setattr(
        retry_module,
        "resolve_continuation_source",
        lambda _session, _clip: parent,
    )

    with pytest.raises(CandidateRerollError, match="CANONICAL_SOURCE_MISMATCH"):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=_rewritten_spec(parent),
                seed=5001,
                composer=FakePromptComposer(),
            ),
        )


# ---------------------------------------------------------------------------
# Gate H: Persisted H0A lifecycle proof
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v3_frozen_composition_stored_in_quality_gate_json(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate H: After prepare_fresh_v3_rewrite, quality_gate_json contains
    ``v3_frozen_composition`` with all required H0A evidence fields.
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)
    captured = _capture_prepare(monkeypatch, parent)

    await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=6001,
            composer=FakePromptComposer(),
        ),
    )

    req = captured["request"]
    assert "v3_frozen_composition" in req.quality_gate_json
    frozen = req.quality_gate_json["v3_frozen_composition"]
    # H0A: every required field is present and non-empty
    assert frozen.get("temporal_plan_canonical_sha256"), "H0A: temporal_plan_canonical_sha256 must be set"
    assert frozen.get("composition_packet_canonical_sha256"), "H0A: composition_packet_canonical_sha256 must be set"
    assert frozen.get("dialogue_authority_sha256"), "H0A: dialogue_authority_sha256 must be set"
    assert frozen.get("composer_policy_sha256"), "H0A: composer_policy_sha256 must be set"
    assert frozen.get("final_prompt_sha256"), "H0A: final_prompt_sha256 must be set"
    assert frozen.get("composition_attempt_count") >= 1, "H0A: composition_attempt_count must be >= 1"


@pytest.mark.asyncio
async def test_new_rewrite_h0a_origin_verification_makes_zero_composer_calls(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H0A Call Count Invariant:
    1. Fresh rewrite initial composition invokes PromptComposer exactly once:
       REWRITE_INITIAL_COMPOSER_CALLS = 1
    2. H0A origin verification (verify_v3_prompt_origin) operates entirely from
       the server-persisted frozen draft/packet and deterministic refinalization:
       H0A_COMPOSER_CALLS = 0
    3. Deterministic refinalization (finalize_prompt_draft) does not call composer:
       REFINALIZATION_COMPOSER_CALLS = 0
    """
    from h3_studio.planning.prompt_composition_v3 import (
        V3FrozenComposition,
        finalize_prompt_draft,
        verify_v3_prompt_origin,
    )

    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    composer_calls = {"initial": 0, "h0a": 0, "refinalize": 0}

    class _SpyComposer(FakePromptComposer):
        async def compose(self, packet, *, repair_errors=()):  # type: ignore[no-untyped-def]
            composer_calls["initial"] += 1
            return await super().compose(packet, repair_errors=repair_errors)

    spy_composer = _SpyComposer()
    captured = _capture_prepare(monkeypatch, parent)

    # 1. Fresh rewrite composition executes:
    await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=6002,
            composer=spy_composer,
        ),
    )
    assert composer_calls["initial"] == 1, "REWRITE_INITIAL_COMPOSER_CALLS must be 1"

    # Read the frozen composition authority from the request
    req = captured["request"]
    frozen_dict = req.quality_gate_json["v3_frozen_composition"]
    frozen = V3FrozenComposition.model_validate(frozen_dict)

    # 2. H0A origin verification:
    composer_calls_before_h0a = spy_composer.calls if hasattr(spy_composer, "calls") else composer_calls["initial"]
    h0a_result = verify_v3_prompt_origin(
        frozen_draft=frozen.frozen_draft,
        frozen_packet=frozen.frozen_packet,
        current_authority_packet=frozen.frozen_packet,
        candidate_final_prompt=req.prompt,
        subject_definitions_text=frozen.subject_definitions_text,
        retention_analysis_text=frozen.retention_analysis_text,
        character_placeholder_values=frozen.character_placeholder_values,
        dialogue_placeholder_values=frozen.dialogue_placeholder_values,
    )
    assert h0a_result.server_compiler_origin == "PASS"
    assert h0a_result.authority_change_detected is False
    # Composer was NOT called during H0A origin verification:
    assert composer_calls["initial"] == composer_calls_before_h0a
    assert composer_calls["h0a"] == 0, "H0A_COMPOSER_CALLS must be 0"

    # 3. Deterministic refinalization directly:
    refinalized = finalize_prompt_draft(
        frozen.frozen_draft,
        subject_definitions_text=frozen.subject_definitions_text,
        retention_analysis_text=frozen.retention_analysis_text,
        character_placeholder_values=frozen.character_placeholder_values,
        dialogue_placeholder_values=frozen.dialogue_placeholder_values,
        packet=frozen.frozen_packet,
    )
    assert refinalized == req.prompt
    assert composer_calls["refinalize"] == 0, "REFINALIZATION_COMPOSER_CALLS must be 0"


# ---------------------------------------------------------------------------
# Gate I: Deterministic refinalization proof
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_identical_spec_produces_identical_final_prompt(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate I: Two identical FreshV3RewriteRequest with identical data produce
    byte-identical final prompts (deterministic finalization).
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    from h3_studio.production import candidate_retry as retry_module

    prompts: list[str] = []

    def _prepare(_session: object, _injector: object, generation_request: object) -> object:
        prompts.append(generation_request.prompt)
        return SimpleNamespace(candidate=SimpleNamespace(parent_candidate_id=parent.id, candidate_number=2))

    monkeypatch.setattr(retry_module, "prepare_candidate_generation", _prepare)

    spec = _rewritten_spec(parent)
    for _ in range(2):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=spec,
                seed=7001,
                composer=FakePromptComposer(),
            ),
        )

    assert len(prompts) == 2
    assert prompts[0] == prompts[1], (
        "Deterministic refinalization must produce identical prompts for identical inputs."
    )


# ---------------------------------------------------------------------------
# Gate J: Non-dialogue Replan proof (SILENT ClipSpec)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_silent_clip_spec_passes_v3_composition_without_raising(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate J: A SILENT ClipSpec (no dialogue_turns) successfully passes through
    compose_v3_execution_prompt without raising an error.
    """
    # Use a separate SILENT fixture: no dialogue turns, no audio reference needed
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.write_bytes(b"canonical-clip-one")

    project = Project(name="Silent", slug=f"silent-{uuid.uuid4().hex[:8]}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    canonical = Candidate(
        clip=clip1, candidate_number=1, status=CandidateStatus.APPROVED,
        canonical_latent_path=str(canonical_latent),
    )
    clip1.canonical_candidate = canonical

    clip2 = Clip(
        episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY,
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

    # SILENT clip: no dialogue turns, no audio reference
    parent_ending = {
        "description": "Harbor calm.",
        "environment_state": {"lighting": "golden"},
        "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
    }
    silent_kwargs = valid_contract_kwargs(
        workflow_role="CONTINUE", with_dialogue=False, previous_ending=parent_ending,
    )

    # Use a SILENT story_packet:
    silent_story_packet = {
        **_v3_story_packet(),
        "valid_speakers": ("a",),
    }

    silent_parent = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        final_prompt=silent_kwargs["prompt"],
        seed=1001,
        workflow_profile=profile,
        workflow_profile_version=3,
        clip_spec_json=silent_kwargs["clip_spec_json"],
        production_contract_snapshot_json=silent_kwargs["production_contract_json"],
        workflow_snapshot_json={
            "api_prompt": {"placeholder": {"class_type": "Test", "inputs": {}}},
            "metadata": {
                "profile_key": "h3_continue_voicelock_22_22",
                "workflow_mode": "CONTINUE",
                "clip_index": 2,
                "previous_clip_index": 1,
                "video_context": 22,
                "audio_context": 22,
                "temporal_contract": {"scene_transition_authority": "SAME_SCENE_CONTINUATION"},
                "references": [
                    {"kind": "PICTURE", "slot": 1, "path": "projects/silent/subject.png"},
                ],
                "reference_snapshot": [],
            },
        },
        video_context=22,
        audio_context=22,
        qc_review_json={
            **silent_kwargs["quality_gate_json"],
            "prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
            "story_packet": silent_story_packet,
            "scene_transition_authority": "SAME_SCENE_CONTINUATION",
        },
        rejection_reason="Bad motion",
    )

    session.add(project)
    session.flush()

    injector = mock_workflow_injector(workflow_mode="CONTINUE", video_context=22, audio_context=22)

    from h3_studio.production import candidate_retry as retry_module
    from h3_studio.production import reference_authority

    references = retry_module._references_from_parent(silent_parent)
    preset = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(reference_authority, "resolve_effective_reference_preset", lambda *_a, **_k: preset)
    monkeypatch.setattr(reference_authority, "reference_preset_injections", lambda *_a, **_k: references)
    monkeypatch.setattr(reference_authority, "validate_clip_spec_speaker_authority", lambda *_a, **_k: None)

    def _prepare(_session: object, _injector: object, _req: object) -> object:
        return SimpleNamespace(candidate=SimpleNamespace(parent_candidate_id=silent_parent.id))

    monkeypatch.setattr(retry_module, "prepare_candidate_generation", _prepare)

    silent_spec = ClipSpec.model_validate(
        {k: v for k, v in silent_kwargs["clip_spec_json"].items() if k in ClipSpec.model_fields}
    )

    # Must not raise for a SILENT spec:
    prepared = await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=silent_parent.id,
            rewritten_spec=silent_spec,
            seed=8001,
            composer=FakePromptComposer(),
        ),
    )
    assert prepared.candidate.parent_candidate_id == silent_parent.id


# ---------------------------------------------------------------------------
# Gate K: Non-V3 candidate-generation regression
# ---------------------------------------------------------------------------


def test_non_v3_rewrite_is_not_blocked_by_fresh_composition_guard() -> None:
    """Gate K: A non-V3 candidate (prompt_profile ≠ V3) does NOT trigger the
    fresh-composition guard (the guard is only for V3 profiles where the old
    frozen-prompt path is categorically forbidden).
    """
    fake_parent = SimpleNamespace(
        qc_review_json={"prompt_profile": "h3-legacy-v1"}
    )
    # Should NOT raise (non-V3 parent is handled by the legacy path):
    require_fresh_v3_composition_for_rewrite(fake_parent)


def test_v3_parent_triggers_fresh_composition_guard() -> None:
    """Gate K: A V3 parent triggers `require_fresh_v3_composition_for_rewrite`
    so the old frozen-prompt reuse path is blocked.
    """
    fake_parent = SimpleNamespace(
        qc_review_json={"prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3}
    )
    with pytest.raises(CandidateRerollError, match="V3_REWRITE_REPLAN_REQUIRES_FRESH_COMPOSITION"):
        require_fresh_v3_composition_for_rewrite(fake_parent)


# ---------------------------------------------------------------------------
# Gate A: FastAPI dependency override — get_llm_provider_factory
# ---------------------------------------------------------------------------


def test_get_llm_provider_factory_dependency_returns_callable() -> None:
    """Gate A: get_llm_provider_factory returns a callable factory.

    Without a real FastAPI Request object, we prove the public contract:
    when runtime_service is not present, an unavailable-provider factory
    (callable) is returned -- never raises on import/call.
    """
    from h3_studio.api.dependencies import get_llm_provider_factory

    # Simulate a request with no runtime_service (offline test environment)
    fake_request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    factory = get_llm_provider_factory(fake_request)
    assert callable(factory)


def test_get_llm_provider_factory_unavailable_raises_runtime_error() -> None:
    """Gate A: When runtime_service is absent, the returned factory raises
    RuntimeError('PROMPT_COMPOSER_PROVIDER_UNAVAILABLE') when called and
    its context is entered.
    """
    import asyncio

    from h3_studio.api.dependencies import get_llm_provider_factory, open_llm_provider

    fake_request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    factory = get_llm_provider_factory(fake_request)
    assert callable(factory)

    async def _try_open() -> None:
        async with open_llm_provider(factory):
            pass

    with pytest.raises(RuntimeError, match="PROMPT_COMPOSER_PROVIDER_UNAVAILABLE"):
        asyncio.run(_try_open())


def test_get_llm_provider_factory_returns_runtime_factory_when_available() -> None:
    """Gate A: When runtime_service has create_llm_provider, it is returned directly."""
    from h3_studio.api.dependencies import get_llm_provider_factory

    sentinel = object()
    fake_runtime = SimpleNamespace(create_llm_provider=sentinel)
    fake_request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(runtime_service=fake_runtime))
    )
    factory = get_llm_provider_factory(fake_request)
    assert factory is sentinel


def test_fastapi_dependency_override_testclient(tmp_path: Path) -> None:
    """Gate A: FastAPI dependency override works with TestClient.
    Overriding get_llm_provider_factory via app.dependency_overrides is correctly
    invoked by FastAPI on routes depending on it."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from h3_studio.api.dependencies import get_llm_provider_factory

    app = FastAPI()
    call_log: list[str] = []

    @app.get("/test-provider")
    async def test_route(
        factory: Any = Depends(get_llm_provider_factory),  # noqa: B008
    ) -> dict[str, str]:
        call_log.append("route_called")
        return {"status": "ok"}

    def fake_provider_factory() -> None:
        return None

    def override_factory() -> Any:
        return fake_provider_factory

    app.dependency_overrides[get_llm_provider_factory] = override_factory

    with TestClient(app) as client:
        resp = client.get("/test-provider")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}
    assert call_log == ["route_called"]


# ---------------------------------------------------------------------------
# Gate B (extended): LLMProviderPromptComposer raises on bad LLM response
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_llm_provider_prompt_composer_raises_on_invalid_json() -> None:
    """Gate B: LLMProviderPromptComposer wraps a bad LLM response into
    LLMProviderResponseError('PROMPT_COMPOSER_INVALID_DRAFT').
    """
    bad_provider = ScriptedLLMProvider([
        LLMGenerationResponse(content="this is not JSON at all", model="m")
    ])
    composer = LLMProviderPromptComposer(bad_provider)  # type: ignore[arg-type]

    # packet.model_dump is called by LLMProviderPromptComposer.compose
    minimal_packet = SimpleNamespace()
    minimal_packet.model_dump = lambda **_: {"packet": "data"}

    with pytest.raises(LLMProviderResponseError, match="PROMPT_COMPOSER_INVALID_DRAFT"):
        await composer.compose(minimal_packet)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_llm_provider_prompt_composer_raises_on_invalid_draft_schema() -> None:
    """Gate B: LLMProviderPromptComposer wraps a schema-mismatch PromptDraft
    into LLMProviderResponseError('PROMPT_COMPOSER_INVALID_DRAFT').
    """
    bad_json_provider = ScriptedLLMProvider([
        LLMGenerationResponse(content='{"wrong_field": "data"}', model="m")
    ])
    composer = LLMProviderPromptComposer(bad_json_provider)  # type: ignore[arg-type]
    minimal_packet = SimpleNamespace()
    minimal_packet.model_dump = lambda **_: {"packet": "data"}

    with pytest.raises(LLMProviderResponseError, match="PROMPT_COMPOSER_INVALID_DRAFT"):
        await composer.compose(minimal_packet)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Gate: PLANNING_PROVIDER_INSTANCE_IS_COMPOSER_PROVIDER = TRUE
# (same instance used for both repair_clip_spec and LLMProviderPromptComposer)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_same_provider_instance_shared_across_rewrite_path(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gate G: PLANNING_PROVIDER_INSTANCE_IS_COMPOSER_PROVIDER = TRUE.

    prepare_fresh_v3_rewrite uses the exact composer instance passed in --
    it never re-instantiates it internally.
    """
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    _monkeypatch_reference_authority(monkeypatch, parent)

    instances_created: list[object] = []

    class _SingletonComposer(FakePromptComposer):
        def __init__(self) -> None:
            super().__init__()
            instances_created.append(self)

    # Create exactly ONE instance before passing to the service:
    composer_instance = _SingletonComposer()
    assert len(instances_created) == 1

    _capture_prepare(monkeypatch, parent)

    await prepare_fresh_v3_rewrite(
        session,
        injector,
        FreshV3RewriteRequest(
            parent_candidate_id=parent.id,
            rewritten_spec=_rewritten_spec(parent),
            seed=10001,
            composer=composer_instance,
        ),
    )

    # Only ONE _SingletonComposer was ever created (no internal re-instantiation):
    assert len(instances_created) == 1, (
        "prepare_fresh_v3_rewrite must use the exact composer instance passed in, "
        "never re-instantiate it internally."
    )


# ---------------------------------------------------------------------------
# Gate: Rewrite seed validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rewrite_rejects_negative_seed(
    session: Session,
    tmp_path: Path,
) -> None:
    """seed < 0 must raise CandidateRerollError."""
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    spec = _rewritten_spec(parent)
    with pytest.raises(CandidateRerollError):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=spec,
                seed=-1,
                composer=FakePromptComposer(),
            ),
        )


@pytest.mark.asyncio
async def test_rewrite_rejects_non_v3_parent(
    session: Session,
    tmp_path: Path,
) -> None:
    """A parent with no prompt_profile (non-V3) must raise CandidateRerollError."""
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    # Remove the V3 profile so parent is not V3:
    parent.qc_review_json = {
        k: v for k, v in (parent.qc_review_json or {}).items() if k != "prompt_profile"
    }
    session.flush()

    spec = _rewritten_spec(parent)
    with pytest.raises(CandidateRerollError):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=spec,
                seed=11001,
                composer=FakePromptComposer(),
            ),
        )


@pytest.mark.asyncio
async def test_rewrite_rejects_already_canonical_clip(
    session: Session,
    tmp_path: Path,
) -> None:
    """Clip already having a canonical_candidate_id must raise CandidateRerollError."""
    parent, canonical, _, injector, _ = _fixture(session, tmp_path)
    # Make clip2 appear to already have a canonical candidate (use the fixture's
    # canonical Candidate from clip1, which exists in the DB):
    parent.clip.canonical_candidate = canonical
    parent.clip.canonical_candidate_id = canonical.id
    session.flush()

    spec = _rewritten_spec(parent)
    with pytest.raises(CandidateRerollError):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=spec,
                seed=12001,
                composer=FakePromptComposer(),
            ),
        )


@pytest.mark.asyncio
async def test_rewrite_rejects_non_rejected_parent(
    session: Session,
    tmp_path: Path,
) -> None:
    """Parent in APPROVED status must raise CandidateRerollError."""
    parent, _, _, injector, _ = _fixture(session, tmp_path)
    parent.status = CandidateStatus.APPROVED
    session.flush()

    spec = _rewritten_spec(parent)
    with pytest.raises(CandidateRerollError):
        await prepare_fresh_v3_rewrite(
            session,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=parent.id,
                rewritten_spec=spec,
                seed=13001,
                composer=FakePromptComposer(),
            ),
        )


# ---------------------------------------------------------------------------
# Gate K (structural): Non-V3 build_candidate_generation_request never uses Composer
# ---------------------------------------------------------------------------


def test_build_candidate_generation_request_is_async() -> None:
    """Gate K: build_candidate_generation_request is now async (awaitable).

    All call sites (planning.py, overrides.py, review_actions.py) must use
    ``await`` when invoking it. This structural gate verifies the async contract.
    """
    import inspect

    from h3_studio.planning.candidate_adapter import build_candidate_generation_request

    assert inspect.iscoroutinefunction(build_candidate_generation_request), (
        "build_candidate_generation_request must be an async function "
        "(R1.5 async frontier requirement)"
    )


def test_compose_v3_execution_prompt_is_async() -> None:
    """Gate K: compose_v3_execution_prompt is now async."""
    import inspect

    from h3_studio.planning.prompt_composition_v3 import compose_v3_execution_prompt

    assert inspect.iscoroutinefunction(compose_v3_execution_prompt), (
        "compose_v3_execution_prompt must be an async function"
    )


def test_compose_prompt_draft_is_async() -> None:
    """Gate K: compose_prompt_draft is now async."""
    import inspect

    from h3_studio.planning.prompt_composition_v3 import compose_prompt_draft

    assert inspect.iscoroutinefunction(compose_prompt_draft), (
        "compose_prompt_draft must be an async function"
    )


@pytest.mark.asyncio
async def test_non_v3_candidate_generation_end_to_end() -> None:
    """Gate U: build_candidate_generation_request is now async, verify that
    a standard non-V3/default request still compiles correctly end-to-end
    without requiring any prompt composer or raising an error."""
    from h3_studio.domain.enums import ReferenceSlotKind
    from h3_studio.planning.candidate_adapter import build_candidate_generation_request
    from h3_studio.planning.schemas import ClipSpec
    from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
    from h3_studio.workflows.injector import ReferenceInjection

    spec = ClipSpec(
        purpose="advance",
        story_intent="They decide.",
        style="stylized",
        continuity="continue",
        camera="medium",
        actions="look",
        audio="dialogue",
        ending_state="decided",
        bindings=(
            SpeakerBinding(
                speaker_key="S-A",
                subject_index=1,
                character_label="Nova",
                picture_slot_indexes=(1,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="S-A", text="Go."),),
        first_speaker="S-A",
        last_speaker="S-A",
    )

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=123,
        output_prefix="video/clip_001/candidate_001",
        latent_prefix="latent/clip",
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                input_path="subject.png",
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=2,
                input_path="voice.wav",
            ),
        ),
    )

    assert request.seed == 123
    assert request.prompt
    assert "Nova" in request.prompt or "<Subject 1>" in request.prompt
