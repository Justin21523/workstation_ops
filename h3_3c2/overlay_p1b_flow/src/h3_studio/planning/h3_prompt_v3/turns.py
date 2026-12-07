"""Turn expansion (pure): one ClipSpec -> speaking-turn Clips, one voice each.

turn_split: consecutive lines of the same speaker stay together, a change of speaker starts a new Clip.
duration_split: a single speaker's block longer than 141 frames is cut at sentence, then clause, punctuation.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from h3_studio.planning.h3_prompt_v3.compiler import CONTEXT_LEAD, FPS, MAX_FRAMES, V31Error, parse_vocal_events, plan_frames


def _fits(turns: list[dict], events: int) -> bool:
    return not plan_frames(turns, "START", 124, 22, events)["over_length"]


def _pieces(text: str, pattern: str) -> list[str]:
    return [p.strip() for p in re.split(pattern, text) if p.strip()]


def _split_turn(turn: dict, events: int = 0) -> list[dict]:
    """Greedy packing of punctuation-delimited pieces into turns that each fit one Clip."""
    if _fits([turn], events):
        return [turn]
    pieces: list[str] = []
    for sentence in _pieces(turn["text"], r"(?<=[.!?…])\s+"):
        if _fits([{**turn, "text": sentence}], events):
            pieces.append(sentence)
            continue
        for clause in _pieces(sentence, r"(?<=[,;:—])\s*"):
            if not _fits([{**turn, "text": clause}], events):
                raise V31Error("DIALOGUE_UNSPLITTABLE", f"no punctuation to split: {clause!r}")
            pieces.append(clause)
    packed: list[str] = []
    for piece in pieces:
        if packed and _fits([{**turn, "text": f"{packed[-1]} {piece}"}], events):
            packed[-1] = f"{packed[-1]} {piece}"
        else:
            packed.append(piece)
    return [{**turn, "text": text} for text in packed]


DEFAULT_SWITCH = "short"   # H3-3b4 comparison: 5-frame context beat the 22/5 join and the cut


def resolve_switch(mode: str | None, words: int) -> str:
    """How a change of speaker is joined: "legacy" (22 picture / 5 sound), "short" (5 / 5) or "start" (cut)."""
    mode = mode or "auto"
    return DEFAULT_SWITCH if mode == "auto" else mode


def expand_spec(spec: dict, characters: list[dict], switch_mode: str | None = None) -> list[dict[str, Any]]:
    """Return [{spec, role, speaker_key, estimated_frames, reason}]; a single fitting speaker gives one segment."""
    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    present = list(spec.get("present_subject_keys") or [b["speaker_key"] for b in spec.get("bindings") or []])
    events = parse_vocal_events(list(spec.get("intentional_vocal_events") or []), characters, present)
    units: list[dict] = []
    for turn in turns:
        if units and units[-1]["speaker"] == turn["speaker_key"]:
            units[-1]["turns"].append(turn)
        else:
            units.append({"speaker": turn["speaker_key"], "turns": [turn], "events": []})
    for event in events:
        own = [u for u in units if u["speaker"] == event["speaker_key"]]
        if own:
            (own[-1] if event["after"] else own[0])["events"].append(event)
        else:
            unit = {"speaker": event["speaker_key"], "turns": [], "events": [event]}
            units.insert(len(units) if event["after"] else 0, unit)

    chunks: list[dict] = []
    for unit in units:
        pending: list[dict] = []
        first = True
        unit_events = len(unit["events"])
        split_turns = [piece for idx, t in enumerate(unit["turns"]) for piece in _split_turn(t, unit_events if idx == 0 else 0)]
        for turn in split_turns:
            ev_count = unit_events if first else 0
            if pending and not _fits(pending + [turn], ev_count):
                chunks.append({"speaker": unit["speaker"], "turns": pending, "events": unit["events"] if first else [],
                               "reason": "duration_split"})
                pending, first = [], False
            pending.append(turn)
        chunks.append({"speaker": unit["speaker"], "turns": pending, "events": unit["events"] if first else [],
                       "reason": "duration_split" if not first else "turn_split"})
    if len(chunks) <= 1:
        return [{"spec": spec, "role": "INHERIT", "speaker_key": chunks[0]["speaker"] if chunks else None,
                 "estimated_frames": plan_frames(turns, "START", 124, 22, len(events))["frames"], "reason": "single"}]

    segments = []
    for index, chunk in enumerate(chunks):
        if index == 0:
            role = "INHERIT"
        elif spec.get("shot_plan") == "cut":
            role = "START"
        elif chunks[index - 1]["speaker"] == chunk["speaker"]:
            role = "CONTINUE"
        else:
            words = sum(len(t["text"].split()) for t in chunk["turns"])
            role = "START" if resolve_switch(switch_mode, words) == "start" else "SPEAKER_FIX"
        part = copy.deepcopy(spec)
        part.pop("speech_contract", None)
        if part.get("shot_plan") in ("cut", "split", "continuous_two_shot"):
            part["shot_plan"] = None
        part["dialogue_turns"] = [{**t, "order": i, "interrupts_turn_order": None} for i, t in enumerate(chunk["turns"], 1)]
        part["intentional_vocal_events"] = [e["text"] for e in chunk["events"]]
        part["first_speaker"] = part["last_speaker"] = chunk["speaker"] if chunk["turns"] else None
        next_same = index + 1 < len(chunks) and chunks[index + 1]["speaker"] == chunk["speaker"] and bool(chunk["turns"])
        if next_same:
            part["continuation_next_same_speaker"] = True
        else:
            part.pop("continuation_next_same_speaker", None)
        ending = part.get("planned_ending_state")
        if ending:
            ending.setdefault("speaker_boundary", {}).update(
                first_speaker=part["first_speaker"], last_speaker=part["last_speaker"])
        frames = plan_frames(part["dialogue_turns"], "START" if role == "START" else "CONTINUE", 124, 22, len(chunk["events"]),
                             CONTEXT_LEAD)
        segments.append({"spec": part, "role": role, "speaker_key": chunk["speaker"], "estimated_frames": frames["frames"],
                         "estimated_new_seconds": round((frames["frames"] - (0 if role in ("START", "INHERIT") else 22)) / FPS, 3),
                         "reason": chunk["reason"] if frames["frames"] <= MAX_FRAMES + 22 else "over_length"})
    return segments
