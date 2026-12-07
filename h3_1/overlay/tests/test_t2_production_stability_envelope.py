"""Focused regressions for the evidence-backed T2 production envelope."""

from __future__ import annotations

from h3_studio.domain.enums import SpeechDeliveryIntent
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.quality_contracts import evaluate_speech_operating_point
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import build_dialogue_timing_budget

_BINDING = SpeakerBinding(
    speaker_key="speaker-a",
    subject_index=1,
    character_label="A",
    subject_id="subject-a",
    entity_id="entity-a",
    audio_slot_index=1,
    picture_slot_indexes=(1,),
)


def _spec(text: str, intent: SpeechDeliveryIntent | None) -> ClipSpec:
    turn = DialogueTurn(
        order=1,
        speaker_key="speaker-a",
        text=text,
        delivery_intent=intent,
    )
    return ClipSpec(
        purpose="deliver one authored line",
        story_intent="the character makes a clear point",
        style="warm stylized animation",
        continuity="continuous medium shot",
        camera="static medium shot",
        actions="Character A delivers the line and then settles.",
        audio="quiet environmental ambience",
        ending_state="Character A remains settled.",
        bindings=(_BINDING,),
        dialogue_turns=(turn,),
        first_speaker="speaker-a",
        last_speaker="speaker-a",
    )


def _evaluation(text: str, intent: SpeechDeliveryIntent | None):
    spec = _spec(text, intent)
    budget = build_dialogue_timing_budget(spec, effective_new_footage_sec=5.166667)
    return evaluate_speech_operating_point(spec, timing_budget=budget)


def test_low_occupancy_unqualified_rate_is_blocked_by_rate_not_density() -> None:
    """Batch K: low speech occupancy alone is never blocking (see
    test_supported_rate_replans_the_same_low_density_shape below for the
    proof this exact low-occupancy shape is QUALIFIED at a qualified rate).
    This line is correctly blocked for its actually-unqualified FAST_URGENT
    delivery rate instead.
    """
    evaluation = _evaluation(
        "I finally saw it myself.", SpeechDeliveryIntent.FAST_URGENT
    )

    assert evaluation.decision == "QUALIFICATION_ONLY"
    assert evaluation.reason_code == "DELIVERY_RATE_NOT_EMPIRICALLY_QUALIFIED"
    assert evaluation.word_count == 5
    assert evaluation.speech_occupancy_ratio < 0.50


def test_supported_rate_replans_the_same_low_density_shape() -> None:
    """Batch K: the identical low-occupancy dialogue shape at a qualified
    (NATURAL) delivery rate is QUALIFIED -- low occupancy alone never
    invalidates an otherwise-valid ClipSpec (LOW_SPEECH_OCCUPANCY_ALONE_CAN_BLOCK
    = FALSE). It is reported advisory-only via ``occupancy_below_soft_target``.
    """
    evaluation = _evaluation("I finally saw it myself.", SpeechDeliveryIntent.NATURAL)

    assert evaluation.decision == "QUALIFIED"
    assert evaluation.speech_occupancy_ratio < 0.55  # the old 0.55 boundary
    assert evaluation.reason_code in {
        "LOW_OCCUPANCY_ADVISORY",
        "INSIDE_CURRENT_PRODUCTION_ENVELOPE",
    }


def test_natural_rate_with_comfortable_occupancy_is_qualified() -> None:
    evaluation = _evaluation(
        "The harbor opened beneath the morning light today.",
        SpeechDeliveryIntent.NATURAL,
    )

    assert evaluation.decision == "QUALIFIED"
    assert evaluation.reason_code == "INSIDE_CURRENT_PRODUCTION_ENVELOPE"


def test_aggressive_rate_with_more_occupied_dialogue_remains_lab_only() -> None:
    evaluation = _evaluation(
        "I finally saw it myself and the whole harbor went completely quiet.",
        SpeechDeliveryIntent.FAST_URGENT,
    )

    assert evaluation.decision == "QUALIFICATION_ONLY"
    assert evaluation.reason_code == "DELIVERY_RATE_NOT_EMPIRICALLY_QUALIFIED"


def test_silent_clip_has_no_speech_operating_point() -> None:
    spec = _spec("unused", None).model_copy(update={"dialogue_turns": ()})
    budget = build_dialogue_timing_budget(spec, effective_new_footage_sec=5.166667)

    evaluation = evaluate_speech_operating_point(spec, timing_budget=budget)

    assert evaluation.decision == "NOT_APPLICABLE"
    assert evaluation.reason_code == "NO_AUTHORIZED_SPEECH"
