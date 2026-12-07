"""F15-D Director, camera and dynamic blocking contracts."""

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.h3_prompt_semantic_coverage import evaluate_h3_prompt_semantic_coverage
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.director import (
    SceneDirectorPlan,
    ShotIntent,
    SpatialBlockingIntent,
    assess_shot_continuity,
    assess_spatial_continuity,
    director_prose,
    director_prose_v2,
)
from h3_studio.production.speaker_binding import SpeakerBinding


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="Goal",
        conflict="Conflict",
        required_change="Change",
        valid_speakers=("a", "b"),
        production_constraints={
            "speaker_bindings": [
                SpeakerBinding(
                    speaker_key="a", subject_index=1, character_label="A", audio_slot_index=1
                ).model_dump(mode="json"),
                SpeakerBinding(
                    speaker_key="b", subject_index=2, character_label="B", audio_slot_index=2
                ).model_dump(mode="json"),
            ]
        },
    )


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "A notices the cost of the choice.",
        "story_intent": "Let the hesitation change the relationship.",
        "style": "Naturalistic coastal light.",
        "continuity": "Keep the table and window geometry unchanged.",
        "camera": "a medium two-shot",
        "actions": "A pauses with one hand on the notebook.",
        "audio": "Room tone and distant water.",
        "ending_state": "The choice remains unresolved.",
        "dialogue_mode": "NO_DIALOGUE",
        "scene_director_plan": {
            "visual_objective": "Make the hesitation readable between both subjects.",
            "coverage_strategy": "Keep both faces readable while attention shifts.",
            "camera_style": "Measured observational movement.",
        },
        "shot_intent": {
            "shot_purpose": "TIGHTEN_EMOTION",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium-close composition on A with B readable behind",
            "camera_movement": "DOLLY_IN",
            "movement_direction": "gently forward",
            "movement_speed": "SLOW",
            "movement_target": "A's hesitation",
            "subjects_framed": ["A", "B"],
            "transition_in": "CONTINUOUS",
            "transition_out": "CUT",
        },
        "spatial_blocking": [
            {"subject_index": 1, "horizontal_zone": "CENTER", "depth_zone": "FOREGROUND", "gaze_target": "the notebook"},
            {"subject_index": 2, "horizontal_zone": "RIGHT", "depth_zone": "BACKGROUND", "gaze_target": "A"},
        ],
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def test_moving_shot_prose_contains_start_movement_and_end() -> None:
    shot = ShotIntent(
        shot_purpose="TIGHTEN_EMOTION",
        shot_size="MEDIUM",
        camera_angle="EYE_LEVEL",
        start_framing="a medium two-shot",
        end_framing="a medium-close composition on A",
        camera_movement="DOLLY_IN",
        movement_direction="gently forward",
        movement_speed="SLOW",
        movement_target="A's hesitation",
    )
    prose = director_prose(shot)
    assert "Begin in a medium two-shot" in prose
    assert "pushes in" in prose  # LF2-R4T-F15-G-P2.1: official base-en.txt Push In/Pull Out vocabulary
    assert "ending in a medium-close composition on A" in prose


def test_static_shot_prose_still_states_ending_composition() -> None:
    shot = ShotIntent(
        shot_purpose="HOLD",
        shot_size="MEDIUM",
        camera_angle="EYE_LEVEL",
        start_framing="a medium two-shot",
        end_framing="the same medium two-shot with both faces readable",
    )
    prose = director_prose(shot)
    assert "holds a static shot" in prose  # LF2-R4T-F15-G-P2.1: official base-en.txt Static Shot vocabulary
    assert "ending in the same medium two-shot with both faces readable" in prose


def test_transition_projection_has_one_coherent_camera_boundary_instruction() -> None:
    shot = ShotIntent(
        shot_purpose="REACTION_EMPHASIS",
        shot_size="MEDIUM",
        camera_angle="EYE_LEVEL",
        start_framing="a medium two-shot",
        end_framing="a medium close reaction",
        transition_in="CONTINUOUS",
        transition_out="CUT",
    )
    prose = director_prose(shot)
    assert "continuous scene" not in prose
    assert "leave through the authorized deliberate cut" in prose


def test_compile_preserves_dynamic_blocking_and_director_plan() -> None:
    spec = compile_llm_proposal(_proposal(), _packet())
    assert spec.shot_intent is not None
    assert spec.shot_intent.camera_movement == "DOLLY_IN"
    assert [item.subject_index for item in spec.spatial_blocking] == [1, 2]
    prompt = project_h3_execution_prompt(spec).text
    assert "Begin in a medium two-shot" in prompt
    assert "Subject 1" in prompt and "Subject 2" in prompt


def test_continuity_warns_on_repeated_framing_but_allows_intentional_cut() -> None:
    current = ShotIntent(
        shot_purpose="COVERAGE",
        shot_size="MEDIUM",
        camera_angle="EYE_LEVEL",
        start_framing="medium",
        end_framing="medium",
    )
    previous = {"shot_size": "MEDIUM", "camera_angle": "EYE_LEVEL", "camera_movement": "STATIC"}
    assert "DIRECTOR_REPEATED_FRAMING_REVIEW" in assess_shot_continuity(previous, current)
    cut = current.model_copy(update={"transition_in": "CUT"})
    assert assess_shot_continuity(previous, cut) == ("DIRECTOR_REPEATED_FRAMING_REVIEW",)


def test_spatial_state_is_observed_evidence_and_crossing_is_explicit() -> None:
    prior = {"character_states": {"a": {"subject_index": 1, "horizontal_zone": "LEFT"}}}
    changed = {"subject_index": 1, "horizontal_zone": "RIGHT"}
    warnings = assess_spatial_continuity(prior, [SpatialBlockingIntent.model_validate(changed)])
    assert warnings == ("DIRECTOR_UNMOTIVATED_SPATIAL_CHANGE_REVIEW: subject_index=1",)
    crossing = SpatialBlockingIntent.model_validate({**changed, "motion_action": "crosses behind B"})
    assert assess_spatial_continuity(prior, [crossing]) == ()


def test_director_prompt_coverage_mutations_fail_closed() -> None:
    spec = compile_llm_proposal(_proposal(), _packet())
    result = project_h3_execution_prompt(spec)
    baseline = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert not {
        "DIRECTOR_SCENE_PLAN", "DIRECTOR_SHOT_PURPOSE", "DIRECTOR_SHOT_INTENT",
        "DIRECTOR_SPATIAL_BLOCKING",
    }.intersection(row.obligation_key for row in baseline.blocking_rows)

    mutated_shot = spec.shot_intent.model_copy(update={"end_framing": "a contradictory framing"})
    shot_report = evaluate_h3_prompt_semantic_coverage(
        spec.model_copy(update={"shot_intent": mutated_shot}), result
    )
    assert "DIRECTOR_SHOT_INTENT" in {row.obligation_key for row in shot_report.blocking_rows}

    mutated_blocking = spec.spatial_blocking[0].model_copy(update={"horizontal_zone": "RIGHT"})
    blocking_report = evaluate_h3_prompt_semantic_coverage(
        spec.model_copy(update={"spatial_blocking": (mutated_blocking, *spec.spatial_blocking[1:])}),
        result,
    )
    assert "DIRECTOR_SPATIAL_BLOCKING" in {
        row.obligation_key for row in blocking_report.blocking_rows
    }


# --- H3 Hybrid Prompt Composer V3, Step 2: director_prose_v2 -------------
# Regression coverage for the two confirmed root causes of the R1 V2
# render's natural-language corruption: (1) director_prose()'s
# subjects_framed clause + SceneDirectorPlan.coverage_strategy's
# near-duplicate default both asserting "readable subjects" with no
# dedup; (2) a bare single-word ShotPurpose (COVERAGE/HOLD/TRANSITION)
# surviving V2's old label-only regex strip as an orphan fragment
# ("coverage. Begin in ..."). director_prose_v2 fixes both at the
# source -- single ownership per concept, never serialize-then-scrub.


def test_v2_never_emits_orphan_shot_purpose_fragment() -> None:
    for purpose in ("COVERAGE", "HOLD", "TRANSITION"):
        shot = ShotIntent(
            shot_purpose=purpose,
            start_framing="a medium two-shot",
            end_framing="a medium two-shot",
        )
        prose = director_prose_v2(shot)
        assert prose.split(".")[0].strip().lower() != purpose.lower()
        assert f"{purpose.lower()}." not in prose.lower().split("begin in")[0]
        assert prose.startswith("Begin in a medium two-shot.")


def test_v2_folds_meaningful_shot_purpose_into_opening_clause() -> None:
    shot = ShotIntent(
        shot_purpose="TIGHTEN_EMOTION",
        start_framing="a medium two-shot",
        end_framing="a medium two-shot",
    )
    prose = director_prose_v2(shot)
    assert "tighten emotion" in prose.lower()
    assert prose.count("tighten emotion") == 1


def test_v2_single_owner_readable_subjects_no_duplicate() -> None:
    shot = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="a medium two-shot",
        end_framing="a medium two-shot",
        subjects_framed=("A", "B"),
    )
    scene_plan = SceneDirectorPlan(
        visual_objective="Stage the choice.",
        coverage_strategy="Keep the current story action readable in one deliberate composition.",
    )
    prose = director_prose_v2(shot, scene_plan=scene_plan)
    assert prose.count("readable") == 1
    assert "Keep the current story action readable in one deliberate composition." not in prose


def test_v2_preserves_non_default_coverage_strategy_verbatim() -> None:
    shot = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="a medium two-shot",
        end_framing="a medium two-shot",
        subjects_framed=("A", "B"),
    )
    scene_plan = SceneDirectorPlan(
        visual_objective="Stage the choice.",
        coverage_strategy="Keep both faces readable while attention shifts.",
    )
    prose = director_prose_v2(shot, scene_plan=scene_plan)
    assert "Keep both faces readable while attention shifts." in prose


def test_v2_label_removal_never_removes_neighboring_content() -> None:
    """The old bug: stripping 'Shot purpose:'/'Director guidance:' labels
    via regex could delete/corrupt adjacent real film-instruction prose.
    director_prose_v2 never serializes those labels in the first place,
    so every real ShotIntent/SceneDirectorPlan value must survive intact."""
    shot = ShotIntent(
        shot_purpose="REACTION_EMPHASIS",
        start_framing="a medium two-shot",
        end_framing="a medium close reaction",
        subjects_framed=("A",),
    )
    scene_plan = SceneDirectorPlan(
        visual_objective="Make the hesitation readable.",
        camera_style="Measured observational movement.",
        axis_guidance="Preserve the established screen-direction axis.",
    )
    prose = director_prose_v2(shot, scene_plan=scene_plan)
    assert "Make the hesitation readable." in prose
    assert "Measured observational movement." in prose
    assert "Preserve the established screen-direction axis." in prose
    assert "Shot purpose:" not in prose
    assert "Director guidance:" in prose  # label retained as a real section header, not stripped mid-word


def test_v2_no_duplicate_or_near_duplicate_clause_survives() -> None:
    shot = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="a medium two-shot",
        end_framing="a medium two-shot",
    )
    scene_plan = SceneDirectorPlan(
        visual_objective="Stage the choice.",
        coverage_strategy="Stage the choice.",  # accidental exact duplicate of visual_objective
    )
    prose = director_prose_v2(shot, scene_plan=scene_plan)
    assert prose.count("Stage the choice.") == 1
