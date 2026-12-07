"""Target timeline materialization for MiniMax H3 model-facing prompts.

Converts validated ClipSpec, runtime geometry, and dialogue turns into a
deterministic, time-ordered playback timeline for [Shot 1].
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.domain.enums import SpeechDeliveryIntent, SpeechRate
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speech_contract import DEFAULT_TIMING_PROFILES
from h3_studio.production.speech_delivery import delivery_intent_rate_wps, speech_rate_wps

_WORD_RE = re.compile(r"[\w'-]+")


class TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    event_type: str
    description: str


class ResolvedTargetTimeline(BaseModel):
    """The materialized timeline of events for the current H3 target."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_duration_sec: float = Field(gt=0.0)
    mode: Literal["SPEECH", "SILENT"]
    events: tuple[TimelineEvent, ...] = ()
    has_silent_tail: bool = False

    def to_timeline_prose(self) -> str:
        lines = []
        for ev in self.events:
            lines.append(f"{ev.start_sec:.2f}s-{ev.end_sec:.2f}s: {ev.description}")
        return "\n".join(lines)


def _estimate_words(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _estimate_speech_duration_sec(
    text: str,
    wps: float = 2.5,
    *,
    speech_rate: SpeechRate | None = None,
    delivery_intent: SpeechDeliveryIntent | None = None,
) -> float:
    """Estimate spoken duration for ``text``.

    When ``delivery_intent`` is set, it is the exclusive rate authority
    (reuses the same centralized ``DEFAULT_TIMING_PROFILES`` table
    ``build_dialogue_timing_budget`` uses) -- this must stay wired here,
    not just in the pre-submission budget estimate, or the typed intent
    changes only prose while the real materialized dialogue window (what
    H3 actually receives) stays identical across all three rates. The
    bare ``wps`` default remains the untyped legacy fallback.
    """
    if speech_rate is not None:
        wps = speech_rate_wps(speech_rate, DEFAULT_TIMING_PROFILES["English"])
    elif delivery_intent is not None:
        wps = delivery_intent_rate_wps(delivery_intent, DEFAULT_TIMING_PROFILES["English"])
    words = _estimate_words(text)
    return max(0.8, round(words / max(wps, 0.1), 2))


def _sanitize_silent_event_prose(text: str) -> str:
    """LF2-R4T-F16: Ensure silent timeline intervals never contain speech prose."""
    cleaned = re.sub(r"\bevent-\d+\s*", "", text, flags=re.I)
    patterns = (
        (re.compile(r"\bcontinues walking and talking\b", re.I), "continues walking with lips closed"),
        (re.compile(r"\bwalking and talking\b", re.I), "walking with lips closed"),
        (re.compile(r"\bspeaks with [^,.;]*\b", re.I), "gestures silently"),
        (re.compile(r"\bspeaks excited(?:ly)?\b", re.I), "gestures excitedly"),
        (re.compile(r"\bspeaks clearly and quickly\b", re.I), "moves smoothly"),
        (re.compile(r"\b(speaks|talks|talking|telling the story|recounting)\b", re.I), "gesturing silently"),
        (re.compile(r"\b\(mouth open\)\b", re.I), "(mouth closed)"),
        (re.compile(r"\bmouth open\b", re.I), "mouth closed"),
    )
    for pat, rep in patterns:
        cleaned = pat.sub(rep, cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" .,:;-")


def materialize_target_timeline(
    spec: ClipSpec,
    *,
    effective_duration_sec: float | None = None,
    workflow_role: str | None = None,
    speaker_audio_tags: dict[str, str] | None = None,
    speaker_tokens: dict[str, str] | None = None,
    dialogue_lines: dict[int, str] | None = None,
) -> ResolvedTargetTimeline:
    """Derive a complete, data-driven timeline covering the entire target duration.

    Never hardcodes fixed times; scales according to effective_duration_sec,
    the authored turns, and silent head/tail intent.
    """
    duration = float(effective_duration_sec if effective_duration_sec and effective_duration_sec > 0 else 5.166667)
    duration = round(duration, 2)
    ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda t: t.order))
    audio_tags = speaker_audio_tags or {}
    tokens = speaker_tokens or {}
    dlg_lines = dialogue_lines or {}
    mode: Literal["SPEECH", "SILENT"] = "SPEECH" if (ordered_turns or spec.intentional_vocal_events) else "SILENT"

    events: list[TimelineEvent] = []

    if mode == "SILENT":
        # Divide into continuous physical storytelling beats covering 0.00s -> duration
        t1 = round(duration * 0.35, 2)
        t2 = round(duration * 0.70, 2)

        clean_actions = _sanitize_silent_event_prose(spec.actions)
        events.append(
            TimelineEvent(
                start_sec=0.0,
                end_sec=t1,
                event_type="SILENT_ESTABLISHING",
                description=f"Initial physical action: {clean_actions}. All visible subjects perform quietly with naturally closed lips.",
            )
        )
        events.append(
            TimelineEvent(
                start_sec=t1,
                end_sec=t2,
                event_type="SILENT_ACTION_BEAT",
                description="Physical reaction and presence continue without vocalization; mouths remain closed and relaxed.",
            )
        )
        events.append(
            TimelineEvent(
                start_sec=t2,
                end_sec=duration,
                event_type="SILENT_ENDING_HOLD",
                description=f"Hold the final physical composition into the boundary: {spec.ending_state.rstrip('.')}. Completely silent subjects; environmental soundscape only.",
            )
        )
        return ResolvedTargetTimeline(
            total_duration_sec=duration,
            mode=mode,
            events=tuple(events),
            has_silent_tail=True,
        )

    # mode == "SPEECH"
    silent_head = 0.0
    if spec.silent_head_seconds and float(spec.silent_head_seconds) > 0:
        silent_head = min(float(spec.silent_head_seconds), duration * 0.25)
    else:
        silent_head = 0.35 if duration >= 3.5 else 0.0

    silent_head = round(silent_head, 2)
    if silent_head >= 0.15:
        clean_actions = _sanitize_silent_event_prose(spec.actions)
        events.append(
            TimelineEvent(
                start_sec=0.0,
                end_sec=silent_head,
                event_type="SILENT_HEAD",
                description=f"Establishing physical beat: {clean_actions}. All visible subjects begin with lips naturally closed and no speech.",
            )
        )

    t = silent_head
    bindings_by_key = {b.speaker_key: b for b in spec.bindings}

    estimated_turn_durs = [
        _estimate_speech_duration_sec(
            turn.text,
            speech_rate=getattr(turn, "speech_rate", None),
            delivery_intent=getattr(turn, "delivery_intent", None),
        )
        for turn in ordered_turns
    ]
    total_est_speech = sum(estimated_turn_durs)
    available_speech_window = max(1.0, duration - silent_head - 0.5)

    scale = 1.0
    if total_est_speech > available_speech_window:
        scale = available_speech_window / total_est_speech

    # Bounded closure on BOTH edges: when a turn carries a typed
    # SpeechDeliveryIntent and the spec authored an explicit
    # silent_tail_seconds, cap how much silent time can concentrate into
    # any single contiguous span. A first fix (commit f6ffdec) anchored
    # the tail to the authored duration and put 100% of the remaining
    # slack into ONE pre-dialogue lead-in span -- a real, confirmed
    # improvement (the tail no longer balloons for a fast/short line),
    # but a real post-fix GPU diagnostic (T2-A FAST_URGENT, candidate
    # b1888626, seed 80304) showed unauthorized speech during that new,
    # now-longest, lead-in span instead -- the dead-air-filling behavior
    # relocated rather than disappeared. Direct computation confirmed
    # WHY: concentrating 100% of slack into the lead-in made FAST's lead-in
    # (2.73s) the single LONGEST silent span across all three conditions
    # (SLOW 2.04s, NATURAL 2.48s, FAST 2.73s) -- worse than the original
    # bug's uniform 2.97s tail was for none of the three specifically, but
    # comparably long. The delivery-prose text itself ("speaking quickly,
    # with urgency") is embedded only inside the DIALOGUE_TURN event, never
    # present during the lead-in span, which argues against a prose-
    # semantic cause and for a pure silent-span-length cause instead.
    # Next single-variable test: split the leftover slack across BOTH
    # edges (lead-in and tail) instead of concentrating it in one, so no
    # single silent span grows disproportionately long for any rate.
    any_typed_delivery = any(
        getattr(turn, "delivery_intent", None) is not None for turn in ordered_turns
    )
    tail_reserve = float(getattr(spec, "silent_tail_seconds", 0.0) or 0.0)
    if any_typed_delivery and tail_reserve > 0.0:
        total_scaled_speech = sum(max(0.6, round(d * scale, 2)) for d in estimated_turn_durs)
        handoff_count = sum(
            1
            for i in range(1, len(ordered_turns))
            if ordered_turns[i - 1].speaker_key != ordered_turns[i].speaker_key
        )
        total_span = total_scaled_speech + handoff_count * 0.25
        excess_slack = max(0.0, duration - silent_head - total_span - tail_reserve)
        lead_in_extra = round(excess_slack / 2.0, 2)
        shifted_head = round(silent_head + lead_in_extra, 2)
        shifted_head = min(shifted_head, duration - 0.15)
        if shifted_head > silent_head + 0.05:
            clean_actions = _sanitize_silent_event_prose(spec.actions)
            events.append(
                TimelineEvent(
                    start_sec=silent_head,
                    end_sec=shifted_head,
                    event_type="SILENT_LEAD_IN",
                    description=(
                        f"Continued physical lead-in before speaking: {clean_actions}. "
                        "All visible subjects remain silent with closed lips."
                    ),
                )
            )
        t = shifted_head

    for idx, turn in enumerate(ordered_turns):
        turn_dur = max(0.6, round(estimated_turn_durs[idx] * scale, 2))
        speaker_binding = bindings_by_key.get(turn.speaker_key)
        sub_idx = speaker_binding.subject_index if speaker_binding else (idx + 1)
        token = tokens.get(turn.speaker_key, f"(S{idx+1})")
        tag = audio_tags.get(turn.speaker_key, "")

        if idx > 0 and ordered_turns[idx - 1].speaker_key != turn.speaker_key:
            prev_turn = ordered_turns[idx - 1]
            prev_binding = bindings_by_key.get(prev_turn.speaker_key)
            prev_sub = prev_binding.subject_index if prev_binding else 1
            handoff_dur = 0.25
            if t + handoff_dur < duration - 0.3:
                handoff_end = round(t + handoff_dur, 2)
                events.append(
                    TimelineEvent(
                        start_sec=t,
                        end_sec=handoff_end,
                        event_type="SPEAKER_HANDOFF",
                        description=f"<Subject {prev_sub}> finishes line; mouth closes completely; brief silent beat before <Subject {sub_idx}> begins.",
                    )
                )
                t = handoff_end

        turn_end = round(min(t + turn_dur, duration - 0.15), 2)
        if turn_end <= t:
            turn_end = round(min(t + 0.5, duration), 2)

        present = set(spec.present_subject_keys)
        other_bindings = [
            b for b in spec.bindings
            if b.speaker_key != turn.speaker_key and (not present or b.speaker_key in present)
        ]
        listener_clause = ""
        if other_bindings:
            listener_names = ", ".join(f"<Subject {b.subject_index}> ({b.character_label})" for b in other_bindings)
            listener_clause = f" {listener_names} remain silent with lips fully closed."
        else:
            listener_clause = " All other visible subjects keep lips closed."

        if turn.order in dlg_lines:
            speech_stmt = dlg_lines[turn.order]
        else:
            tag_str = f"{tag} " if tag else ""
            speech_stmt = f"<Subject {sub_idx}> {token} {tag_str}says: <d>[{turn.language}] {turn.text}</d>"

        events.append(
            TimelineEvent(
                start_sec=t,
                end_sec=turn_end,
                event_type="DIALOGUE_TURN",
                description=f"{speech_stmt}. Only <Subject {sub_idx}> articulates speech;{listener_clause}",
            )
        )
        t = turn_end

    has_silent_tail = False
    if duration - t >= 0.25:
        has_silent_tail = True
        clean_ending = _sanitize_silent_event_prose(spec.ending_state)
        events.append(
            TimelineEvent(
                start_sec=t,
                end_sec=duration,
                event_type="SILENT_ENDING_HOLD",
                description=(
                    f"Speaker finishes the line; mouth closes completely. All present subjects remain silent with closed lips; "
                    f"hold the ending physical state: {clean_ending}. "
                    f"NO additional intelligible dialogue occurs."
                ),
            )
        )
    else:
        if events and events[-1].event_type == "DIALOGUE_TURN":
            last_ev = events[-1]
            events[-1] = TimelineEvent(
                start_sec=last_ev.start_sec,
                end_sec=duration,
                event_type=last_ev.event_type,
                description=f"{last_ev.description} Mouth closes completely before the final frame; no further dialogue.",
            )

    return ResolvedTargetTimeline(
        total_duration_sec=duration,
        mode=mode,
        events=tuple(events),
        has_silent_tail=has_silent_tail,
    )
