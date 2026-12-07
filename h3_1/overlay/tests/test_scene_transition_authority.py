from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from h3_studio.api.routes.story_authoring import SceneCreate, SceneUpdate
from h3_studio.db.models import Act, Beat, Episode, PlanningRevision, Project, Scene
from h3_studio.domain.enums import (
    PlanningRevisionType,
    SceneTransitionMode,
    TransitionAuthorityProvenance,
)
from h3_studio.main import create_app
from h3_studio.planning.revision_apply import (
    FullActProposal,
    FullSceneProposal,
    FullStoryPlanPayload,
    RevisionApplyError,
    SceneProposal,
    apply_confirmed_revision,
)
from h3_studio.planning.schemas import StoryPacket
from h3_studio.production.candidate_recovery import RecoverySummary
from h3_studio.story.packet import build_story_packet_context
from h3_studio.story.temporal import (
    resolve_scene_transition_authority,
    resolve_scene_transition_authority_with_provenance,
    validate_scene_transition_payload,
)


@pytest.fixture
def app(settings):
    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(0, 0, 0, 0, 0, ())

    return create_app(settings, startup_recovery=no_recovery)


@pytest.fixture
def episode(session) -> Episode:
    project = Project(name="Scene transition test", slug="scene-transition-test", settings_json={})
    value = Episode(
        project=project,
        episode_number=1,
        title="Transition test episode",
        target_runtime_sec=600,
    )
    session.add(value)
    session.commit()
    session.refresh(value)
    return value


def meta(revision: int, key: str) -> dict[str, object]:
    return {"expected_revision": revision, "idempotency_key": key}


# ---------------------------------------------------------------------------
# Test A, B, C: SceneCreate accepts valid SceneTransitionMode enums
# ---------------------------------------------------------------------------


def test_stage3_a_scene_create_valid_same_scene_continuation_accepted() -> None:
    created = SceneCreate(
        title="Continuation Scene",
        expected_revision=0,
        idempotency_key="sc-continuation",
        transition={"execution_transition": SceneTransitionMode.SAME_SCENE_CONTINUATION.value},
    )
    assert created.transition["execution_transition"] == "SAME_SCENE_CONTINUATION"


def test_stage3_b_scene_create_valid_same_scene_new_shot_accepted() -> None:
    created = SceneCreate(
        title="New Shot Scene",
        expected_revision=0,
        idempotency_key="sc-new-shot",
        transition={"execution_transition": SceneTransitionMode.SAME_SCENE_NEW_SHOT.value},
    )
    assert created.transition["execution_transition"] == "SAME_SCENE_NEW_SHOT"


def test_stage3_c_scene_create_valid_new_scene_reestablish_accepted() -> None:
    created = SceneCreate(
        title="Reestablish Scene",
        expected_revision=0,
        idempotency_key="sc-reestablish",
        transition={"execution_transition": SceneTransitionMode.NEW_SCENE_REESTABLISH.value},
    )
    assert created.transition["execution_transition"] == "NEW_SCENE_REESTABLISH"


# ---------------------------------------------------------------------------
# Test D, E: Invalid enum on SceneCreate and SceneUpdate rejected
# ---------------------------------------------------------------------------


def test_stage3_d_invalid_enum_on_scene_create_rejected() -> None:
    with pytest.raises(ValidationError) as excinfo:
        SceneCreate(
            title="Invalid Transition Scene",
            expected_revision=0,
            idempotency_key="sc-invalid",
            transition={"execution_transition": "BOGUS_INVALID_MODE"},
        )
    assert "invalid SceneTransitionMode" in str(excinfo.value)


def test_stage3_e_invalid_enum_on_scene_update_rejected() -> None:
    with pytest.raises(ValidationError) as excinfo:
        SceneUpdate(
            expected_revision=0,
            idempotency_key="su-invalid",
            transition={"execution_transition": "NOT_A_VALID_MODE"},
        )
    assert "invalid SceneTransitionMode" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Test F, G: Invalid enum via revision_apply and SceneProposal rejected
# ---------------------------------------------------------------------------


def test_stage3_f_invalid_enum_via_revision_apply_rejected(session, episode) -> None:
    act = Act(episode=episode, sequence_number=1, title="Act One")
    session.add(act)
    session.commit()

    payload = {
        "act_id": str(act.id),
        "scenes": [
            {
                "sequence_number": 1,
                "title": "Scene 1",
                "transition": {"execution_transition": "FORGED_ILLEGAL_MODE"},
            }
        ],
    }
    rev = PlanningRevision(
        episode=episode,
        revision_number=1,
        revision_type=PlanningRevisionType.SCENE_PLAN,
        payload_json=payload,
    )
    session.add(rev)
    session.commit()

    with pytest.raises(RevisionApplyError) as excinfo:
        apply_confirmed_revision(session, rev)
    assert "planning revision payload is invalid" in str(excinfo.value)


def test_stage3_g_invalid_enum_via_scene_proposal_rejected() -> None:
    with pytest.raises(ValidationError) as excinfo:
        SceneProposal(
            sequence_number=1,
            title="Proposal Scene",
            transition={"execution_transition": "UNKNOWN_ENUM_VALUE"},
        )
    assert "invalid SceneTransitionMode" in str(excinfo.value)

    with pytest.raises(ValidationError) as excinfo:
        FullSceneProposal(
            sequence_number=1,
            title="Full Proposal Scene",
            transition={"execution_transition": "MALFORMED_TRANSITION"},
        )
    assert "invalid SceneTransitionMode" in str(excinfo.value)

    with pytest.raises(ValidationError) as excinfo:
        FullStoryPlanPayload(
            acts=(
                FullActProposal(
                    sequence_number=1,
                    title="Act One",
                    scenes=(
                        FullSceneProposal(
                            sequence_number=1,
                            title="Scene with bad transition",
                            transition={"execution_transition": "ILLEGAL_MODE"},
                        ),
                    ),
                ),
            )
        )
    assert "invalid SceneTransitionMode" in str(excinfo.value)

    # validate_scene_transition_payload unit checks
    assert validate_scene_transition_payload(None) == {}
    assert validate_scene_transition_payload({}) == {}
    valid_norm = validate_scene_transition_payload({"execution_transition": "SAME_SCENE_CONTINUATION"})
    assert valid_norm["execution_transition"] == "SAME_SCENE_CONTINUATION"
    with pytest.raises(ValueError, match="invalid SceneTransitionMode"):
        validate_scene_transition_payload({"execution_transition": "BAD"})


# ---------------------------------------------------------------------------
# Test H: duplicate_scene cannot persist invalid transition or relation
# ---------------------------------------------------------------------------


def test_stage3_h_duplicate_scene_cannot_persist_invalid_transition(app, episode, session) -> None:
    with TestClient(app) as client:
        # Create an act
        act_res = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(0, "act-dup"), "title": "Act for Duplicate"},
        )
        assert act_res.status_code == 200, act_res.text
        act_id = act_res.json()["acts"][0]["id"]

        # Create scene 1 with SAME_SCENE_CONTINUATION
        scene_res = client.post(
            f"/api/v1/story/acts/{act_id}/scenes",
            json={
                **meta(1, "scene-dup-1"),
                "title": "Source Scene",
                "location": "Warehouse",
                "transition": {"execution_transition": "SAME_SCENE_CONTINUATION"},
            },
        )
        assert scene_res.status_code == 200, scene_res.text
        source_id = scene_res.json()["acts"][0]["scenes"][0]["id"]

        # Duplicate the scene
        dup_res = client.post(
            f"/api/v1/story/scenes/{source_id}/duplicate",
            json=meta(2, "dup-action-1"),
        )
        assert dup_res.status_code == 200, dup_res.text
        scenes = dup_res.json()["acts"][0]["scenes"]
        assert len(scenes) == 2
        cloned_scene = scenes[1]

        # The clone is a distinct scene entity; its explicit transition cannot continue
        # another scene as same-scene, so it must have been normalized to NEW_SCENE_REESTABLISH
        assert cloned_scene["transition"]["execution_transition"] == "NEW_SCENE_REESTABLISH"

        # Verify DB directly: duplicate never persisted invalid continuation
        clone_db = session.get(Scene, uuid.UUID(cloned_scene["id"]))
        assert clone_db is not None
        assert clone_db.transition_json["execution_transition"] == "NEW_SCENE_REESTABLISH"


# ---------------------------------------------------------------------------
# Test I: Explicit NEW_SCENE_REESTABLISH + same location -> NEW_SCENE_REESTABLISH
# ---------------------------------------------------------------------------


def test_stage3_i_explicit_new_scene_reestablish_with_same_location() -> None:
    current = {"location": "Harbor", "scene_id": "scene-2"}
    previous = {"location": "Harbor", "scene_id": "scene-1"}

    res = resolve_scene_transition_authority_with_provenance(
        current,
        previous,
        explicit_transition=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    assert res.mode == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert res.provenance == TransitionAuthorityProvenance.EXPLICIT_STORY

    # Also check via convenience resolver
    mode = resolve_scene_transition_authority(
        current,
        previous,
        explicit_transition="NEW_SCENE_REESTABLISH",
    )
    assert mode == SceneTransitionMode.NEW_SCENE_REESTABLISH


# ---------------------------------------------------------------------------
# Test J: Explicit SAME_SCENE_CONTINUATION + different Scene ID -> CONFLICT
# ---------------------------------------------------------------------------


def test_stage3_j_explicit_same_scene_continuation_different_scene_id_fails_closed() -> None:
    current = {"location": "Harbor", "scene_id": "scene-B"}
    previous = {"location": "Harbor", "scene_id": "scene-A"}

    with pytest.raises(ValueError) as excinfo:
        resolve_scene_transition_authority(
            current,
            previous,
            explicit_transition=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        )
    assert "SCENE_TRANSITION_AUTHORITY_CONFLICT" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Test K: Explicit SAME_SCENE_NEW_SHOT + different Scene ID -> CONFLICT
# ---------------------------------------------------------------------------


def test_stage3_k_explicit_same_scene_new_shot_different_scene_id_fails_closed() -> None:
    current = {"location": "Studio", "scene_id": "scene-B"}
    previous = {"location": "Studio", "scene_id": "scene-A"}

    with pytest.raises(ValueError) as excinfo:
        resolve_scene_transition_authority(
            current,
            previous,
            explicit_transition=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
        )
    assert "SCENE_TRANSITION_AUTHORITY_CONFLICT" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Test L: No explicit transition + different valid location -> legacy fallback NEW_SCENE_REESTABLISH
# ---------------------------------------------------------------------------


def test_stage3_l_legacy_fallback_different_location() -> None:
    current = {"location": "Harbor"}
    previous = {"location": "Control Room"}

    res = resolve_scene_transition_authority_with_provenance(
        current,
        previous,
        explicit_transition=None,
    )
    assert res.mode == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert res.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK


# ---------------------------------------------------------------------------
# Test M: No explicit transition + same location -> fallback SAME_SCENE_CONTINUATION
# ---------------------------------------------------------------------------


def test_stage3_m_legacy_fallback_same_location() -> None:
    current = {"location": "Harbor"}
    previous = {"location": "Harbor"}

    res = resolve_scene_transition_authority_with_provenance(
        current,
        previous,
        explicit_transition=None,
    )
    assert res.mode == SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert res.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK


# ---------------------------------------------------------------------------
# Test N: Missing / blank location behavior deterministic
# ---------------------------------------------------------------------------


def test_stage3_n_missing_and_blank_locations_deterministic() -> None:
    # Blank whitespace previous location
    res1 = resolve_scene_transition_authority_with_provenance(
        {"location": "Harbor"},
        {"location": "   "},
        explicit_transition=None,
    )
    assert res1.mode == SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert res1.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK

    # Blank current location
    res2 = resolve_scene_transition_authority_with_provenance(
        {"location": "   "},
        {"location": "Harbor"},
        explicit_transition=None,
    )
    assert res2.mode == SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert res2.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK

    # Both missing
    res3 = resolve_scene_transition_authority_with_provenance(
        {},
        None,
        explicit_transition=None,
    )
    assert res3.mode == SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert res3.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK

    # Normalized-equivalent location with different whitespace and casing
    res4 = resolve_scene_transition_authority_with_provenance(
        {"location": "  Harbor  "},
        {"location": "harbor"},
        explicit_transition=None,
    )
    assert res4.mode == SceneTransitionMode.SAME_SCENE_CONTINUATION
    assert res4.provenance == TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK


# ---------------------------------------------------------------------------
# Test O, P: StoryPacket contains typed transition authority and provenance
# ---------------------------------------------------------------------------


def test_stage3_o_and_p_storypacket_typed_transition_and_provenance(session, episode) -> None:
    act = Act(episode=episode, sequence_number=1, title="Act One")
    scene = Scene(
        act=act,
        sequence_number=1,
        title="First Scene",
        location="Harbor",
        transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"},
    )
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat 1",
    )
    session.add_all([act, scene, beat])
    session.commit()

    packet_dict = build_story_packet_context(episode, runtime_first_enabled=False)
    packet = StoryPacket.model_validate(packet_dict)
    assert isinstance(packet.scene_transition_authority, SceneTransitionMode)
    assert packet.scene_transition_authority == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert isinstance(packet.scene_transition_provenance, TransitionAuthorityProvenance)
    assert packet.scene_transition_provenance == TransitionAuthorityProvenance.EXPLICIT_STORY
    assert packet.current_temporal_authority.get("transition_provenance") == "EXPLICIT_STORY"


# ---------------------------------------------------------------------------
# Test Q: Explicit authority cannot be overwritten downstream by location fallback
# ---------------------------------------------------------------------------


def test_stage3_q_downstream_cannot_overwrite_explicit_authority() -> None:
    # Construct a StoryPacket with explicit NEW_SCENE_REESTABLISH even though location matches
    packet = StoryPacket(
        episode_title="Test Episode",
        clip_index=2,
        act_title="Act 1",
        scene_title="Scene 1",
        beat_title="Beat 1",
        goal="Reach Harbor",
        conflict="Storm",
        required_change="Anchor ship",
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        scene_transition_provenance=TransitionAuthorityProvenance.EXPLICIT_STORY,
        current_temporal_authority={"location": "Harbor"},
        previous_actual_ending_state={"location": "Harbor"},
    )

    # Downstream consumers take packet.scene_transition_authority directly
    assert packet.scene_transition_authority == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert packet.scene_transition_provenance == TransitionAuthorityProvenance.EXPLICIT_STORY

    # When resolving transition downstream with packet authority as explicit_transition:
    # Matching locations ("Harbor" == "Harbor") MUST NOT downgrade it to SAME_SCENE_CONTINUATION
    downstream_resolved = resolve_scene_transition_authority(
        packet.current_temporal_authority,
        packet.previous_actual_ending_state,
        explicit_transition=packet.scene_transition_authority,
    )
    assert downstream_resolved == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert downstream_resolved != SceneTransitionMode.SAME_SCENE_CONTINUATION
