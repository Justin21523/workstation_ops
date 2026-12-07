"""Semantic coverage for r5-v3.1: authority fields exist in the ClipSpec, the compile log accounts for them, and the
prompt has the required structure (see h3_3a/h3_semantic_coverage_map.md). Free text is not compared verbatim."""

from __future__ import annotations

import re
from typing import Any

SECTIONS = ("subject_definitions:", "summary:", "retention_analysis:", "detailed_description:",
            "overall_soundscape:", "non_diegetic_music:")
BASE_SECTIONS = ("integrated_multimodal_description:", "overall_soundscape:", "non_diegetic_music:")
PLANNING_PHRASES = ("dramatic objective", "director guidance", "shot purpose", "scene continuity mode", "execution timeline",
                    "preserve the authorized", "additional authored continuity")


def check_v31(spec: dict, compiled: dict[str, Any]) -> list[str]:
    """Return the list of violated obligations (empty = pass)."""
    bad: list[str] = []
    prompt = compiled["prompt"]
    if compiled.get("empty_plate"):
        positions = [prompt.find(s) for s in BASE_SECTIONS]
        if -1 in positions or positions != sorted(positions):
            return ["SECTION_STRUCTURE"]
        body = prompt[positions[0]:positions[1]]
        sound = prompt[positions[1]:positions[2]]
        for field in ("purpose", "story_intent", "actions", "audio", "camera", "ending_state", "continuity", "style"):
            if not str(spec.get(field) or "").strip():
                bad.append(f"AUTHORITY_FIELD_MISSING:{field}")
        if any(p in prompt.lower() for p in PLANNING_PHRASES):
            bad.append("PLANNING_PROSE")
        if re.search(r"\d+\.\d+s\s*-", prompt):
            bad.append("TIME_WINDOW")
        if re.search(r"\b(no|not|never|without|avoid|don't|nothing)\b", prompt.replace("N/A", ""), re.I):
            bad.append("NEGATION")
        if "<d>" in prompt or "<Audio" in prompt:
            bad.append("NO_DIALOGUE_SILENCE_CONTRACT")
        if "Opening cleanly from the initial frame" not in body or "The setting is " not in body:
            bad.append("SCENE_AUTHORITY")
        if compiled.get("visual_style") and compiled["visual_style"] not in body:
            bad.append("PROJECT_VISUAL_STYLE")
        if len(sound.split()) < 3:
            bad.append("AMBIENCE_FOLEY")
        return bad
    positions = [prompt.find(s) for s in SECTIONS]
    if -1 in positions or positions != sorted(positions):
        return ["SECTION_STRUCTURE"]
    detailed = prompt[positions[3]:positions[4]]
    sound = prompt[positions[4]:positions[5]]
    outside = re.sub(r"<d>.*?</d>", "", prompt)
    for field in ("purpose", "story_intent", "actions", "audio", "camera", "ending_state", "continuity", "style"):
        if not str(spec.get(field) or "").strip():
            bad.append(f"AUTHORITY_FIELD_MISSING:{field}")
    if any(p in outside.lower() for p in PLANNING_PHRASES):
        bad.append("PLANNING_PROSE")
    if re.search(r"\d+\.\d+s\s*-", outside):
        bad.append("TIME_WINDOW")
    if re.search(r"\b(no|not|never|without|avoid|don't|nothing)\b", outside.replace("N/A", ""), re.I):
        bad.append("NEGATION")
    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    spoken = re.findall(r"<d>\[\w+\] (.*?)</d>", prompt)
    if len(spoken) != len(turns) or any(s not in (t["text"].strip(), t["text"].strip() + ".") for s, t in zip(spoken, turns)):
        bad.append("DIALOGUE_EXACT_SEGMENT_OR_ORDER")
    bound = {b["speaker_key"]: b for b in compiled["bindings"]}
    for turn, before in zip(turns, detailed.split("<d>")):
        b = bound.get(turn["speaker_key"])
        if not b or f"<Subject {b['subject']}> (S{b['sx']})" not in before[-320:] or f"<Audio {b['audio']}>" not in before[-120:]:
            bad.append("SPEAKER_DIALOGUE_ASSOCIATION")
    for after in detailed.split("</d>")[1:]:
        if compiled.get("continuation_next_same_speaker"):
            if not re.match(r"^ <Subject \d+> (?:closes \w+ lips|maintains natural speaking momentum)", after):
                bad.append("SPEAKER_HANDOFF")
        elif not re.match(r"^ <Subject \d+> closes \w+ lips", after):
            bad.append("SPEAKER_HANDOFF")
    for b in compiled["bindings"]:
        if f"<Subject {b['subject']}> is " not in prompt or f"<Picture {b['picture_slot']}>" not in prompt:
            bad.append("PRESENT_SUBJECTS")
        if b["audio"] and f"<Audio {b['audio']}>: reference - " not in prompt:
            bad.append("REFERENCE_VOICE_ROLES")
    events = compiled.get("vocal_events") or []
    for event in events:
        b = bound.get(event["speaker_key"])
        if not b or not b["audio"] or event["phrase"] not in detailed:
            bad.append("INTENTIONAL_VOCAL_EVENTS")
    if len(events) != len(spec.get("intentional_vocal_events") or []) and compiled["compiler_version"] != "r5-v3.1":
        bad.append("INTENTIONAL_VOCAL_EVENTS")
    if not turns and ("<d>" in prompt or (not events and "<Audio" in prompt)):
        bad.append("NO_DIALOGUE_SILENCE_CONTRACT")
    if turns and "[reference generation + audio reference]" not in prompt:
        bad.append("SUMMARY_TASK")
    if compiled.get("visual_style") and compiled["visual_style"] not in detailed:
        bad.append("PROJECT_VISUAL_STYLE")
    if "The setting is " not in detailed:
        bad.append("SCENE_AUTHORITY")
    if len(sound.split()) < 3:
        bad.append("AMBIENCE_FOLEY")
    if detailed.count("[Shot ") != compiled["shot_count"]:
        bad.append("SHOT_STRUCTURE")
    for key, block in compiled["blocking"].items():
        if compiled["blocking_source"].get(key) == "clip_spec" and block["start"] not in detailed:
            bad.append("DIRECTOR_SPATIAL_BLOCKING")
    return list(dict.fromkeys(bad))
