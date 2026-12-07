"""Pure r5-v3.1 compiler: (ClipSpec dict, frozen inputs) -> prompt, frames, binding log. No I/O, no clock.

Per Clip bindings: <Subject k> follows speaking order then silent present characters; (Sx) follows the order of
actual vocal events (MiniMax ref-en.txt section 5); <Audio n> = n = x and ref_audios.ref_audio_{n-1}; <Picture k>
belongs to <Subject k>. ``settings.numbering == "roster"`` (experiment only) keeps registry order instead.
Free text from the ClipSpec is rewritten, never copied blindly; every removal is logged. Nothing about a place, a
look or a screen side is invented here: all of it comes from ``inputs``.
"""

from __future__ import annotations

import math
import re
from typing import Any

COMPILER_VERSION = "r5-v3.4"
LEGACY_VERSION = "r5-v3.1"
VERSIONS = (LEGACY_VERSION, "r5-v3.2", "r5-v3.3", COMPILER_VERSION)
LEAD_VERSIONS = ("r5-v3.3", COMPILER_VERSION)
# r5-v3.3: a Clip with a context head loses its first context frames, so speech starts after them plus this lead.
CONTEXT_LEAD = 0.3
MAX_REF_IMAGES = 9      # official MiniMaxH3ReferenceToVideo node: ref_images max=9, ref_audios max=3
EVENT_SEC = 1.0
VOCAL_EVENTS = {
    "laugh": (r"laugh|chuckl|giggl", "lets out a short, warm, wordless laugh"),
    "gasp": (r"gasp", "draws a quick, surprised gasp"),
    "sigh": (r"sigh", "breathes out a soft, long sigh"),
    "exclaim": (r"exclaim|exclamation|cheer|yelp", "gives a bright, wordless exclamation of surprise"),
}
FPS = 24
MIN_FRAMES, MAX_FRAMES = 73, 141
SEC_PER_WORD, BREATH, HEAD, NEW_SCENE_HEAD, TAIL = 0.25, 0.4, 0.3, 0.75, 1.0
MIN_TURN_SEC, MAX_SPEAKER_CHANGES = 0.6, 3
REF_MIN_SEC, REF_MAX_SEC, REF_TOTAL_SEC = 2.0, 15.0, 15.0

NEGATION = re.compile(r"\b(no|not|never|none|nothing|nobody|without|avoid|cannot|can't|don't|doesn't|isn't|aren't|neither|nor)\b", re.I)
PLANNING = re.compile(r"\b(canonical|clip|continuity|scene_continuity|authorized|prior|boundary|establishing|tool|director|purpose|"
                      r"audience|beat|dialogue|tail|silent|silence|silently|reestablishment)\b", re.I)
SPEECH_VERB = re.compile(r"\b(speak\w*|say\w*|said|ask\w*|answer\w*|repl\w+|question\w*|affirm\w*|press\w+|tell\w*|talk\w*|call\w*|"
                         r"shout\w*|whisper\w*|exclaim\w*|explain\w*|describ\w*|promis\w*|confirm\w*|respond\w*|greet\w*|laugh\w*|"
                         r"voice\w*|word\w*|line|lines|conversation|chat\w*|mention\w*|recount\w*|shar(?:e|es|ing))\b", re.I)
DELIVERY = {"FAST_URGENT": "quickly and urgently", "SLOW_DELIBERATE": "slowly and deliberately"}
POSITIVE_REWRITES = [
    (re.compile(r",?\s*without (articulating|speaking|vocalizing)", re.I), ""),
    (re.compile(r"\bglide silently\b", re.I), "glide"),
    (re.compile(r"\bcompletely silent\b", re.I), "quiet"),
]
SIDES = {"left": "on the left side of the frame", "right": "on the right side of the frame",
         "center": "at the center of the frame", "centre": "at the center of the frame"}


class V31Error(ValueError):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", text))


def legal_frames(frames: float) -> int:
    """Smallest 17k+5 frame count >= frames."""
    k = math.ceil((math.ceil(frames - 1e-9) - 5) / 17)
    return 17 * max(k, 0) + 5


def parse_vocal_events(events: list[str], characters: list[dict], present: list[str]) -> list[dict]:
    """Free-text events -> {speaker_key, kind, after, text}. Anything unsupported or ownerless is an error, never dropped."""
    out = []
    for text in events or []:
        kinds = [k for k, (pattern, _) in VOCAL_EVENTS.items() if re.search(pattern, text, re.I)]
        if len(kinds) != 1:
            raise V31Error("VOCAL_EVENT_UNSUPPORTED", f"{text!r}: supported kinds are {sorted(VOCAL_EVENTS)}, one per event")
        owners = [c["speaker_key"] for c in characters
                  if re.search(rf"\b({re.escape(c['name'])}|{re.escape(c['speaker_key'])})\b", text, re.I)]
        if not owners and len(present) == 1:
            owners = list(present)
        if len(owners) != 1 or owners[0] not in present:
            raise V31Error("VOCAL_EVENT_OWNER_MISSING", f"{text!r}: name exactly one present character")
        out.append({"speaker_key": owners[0], "kind": kinds[0], "after": bool(re.search(r"\bafter\b", text, re.I)), "text": text})
    return out


def timestamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 60000:02d}:{(ms % 60000) / 1000:06.3f}"


def plan_frames(turns: list[dict], mode: str, planned_frames: int, context_frames: int, events: int = 0,
                lead: float = 0.0, head_sec: float = HEAD) -> dict[str, Any]:
    context = context_frames if mode == "CONTINUE" else 0
    if not turns and not events:
        return {"frames": legal_frames(planned_frames), "content_seconds": None, "over_length": False}
    seconds = (head_sec + sum(word_count(t["text"]) * SEC_PER_WORD for t in turns) + BREATH * max(len(turns) - 1, 0) + TAIL
               + EVENT_SEC * events + (lead if context else 0.0))
    extra = lead if context else 0.0   # the lead lengthens the Clip; it never takes room away from the words
    content = legal_frames(seconds * FPS)
    clamped = min(max(content, MIN_FRAMES), legal_frames(MAX_FRAMES + extra * FPS) if extra else MAX_FRAMES)
    return {"frames": legal_frames(clamped + context), "content_seconds": round(seconds, 3), "over_length": legal_frames((seconds - extra) * FPS) > MAX_FRAMES}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|;\s*", text or "") if s.strip(" .;")]


def _period(text: str) -> str:
    text = text.strip().rstrip(";,")
    text = re.sub(r"^(Ambience|Ambient|Audio|SFX)\s*:\s*", "", text)
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _clean(text: str, field: str, log: list, *, planning: bool = False, speech: bool = False, absent: tuple[str, ...] = ()) -> list[str]:
    out = []
    for sentence in _sentences(text):
        original = sentence
        for pattern, repl in POSITIVE_REWRITES:
            sentence = pattern.sub(repl, sentence)
        if speech and SPEECH_VERB.search(sentence):
            clauses = [c.strip() for c in re.split(r"(?:,\s*(?:and|as|while|then)?\s*|\s+(?:and|as|while|then)\s+|;\s*)", sentence, flags=re.I) if c.strip()]
            physical = [
                re.sub(r"^(?:with\s+)?(?:his|her|their)\s+", "", c, flags=re.I).strip()
                for c in clauses
                if not SPEECH_VERB.search(c) and not NEGATION.search(c)
            ]
            # Drop fragments missing an active verb/subject when stripped mid-clause unless meaningful physical prose remains
            physical = [c for c in physical if len(c.split()) >= 2]
            sentence = ", ".join(physical) if physical else ""
        reason = None
        if not sentence.strip(" ."):
            reason = "speech clause"
        elif NEGATION.search(sentence):
            reason = "negation"
        elif planning and PLANNING.search(sentence):
            reason = "planning prose"
        elif any(re.search(rf"\b{re.escape(n)}\b", sentence, re.I) for n in absent):
            reason = "mentions an absent character"
        if reason:
            log.append({"field": field, "dropped": original, "reason": reason})
            continue
        if sentence != original:
            log.append({"field": field, "rewritten": original, "to": sentence})
        out.append(_period(sentence))
    return out


_STATIC_ONLY_WORDS = re.compile(
    r"^(?:a\s+|an\s+|the\s+)?(?:extreme[-_ ]+wide|wide|establishing|medium[-_ ]+wide|medium[-_ ]+close[-_ ]?up|"
    r"close[-_ ]?up|closeup|medium|two[-_ ]?shot|group\s+shot|over[-_ ]the[-_ ]shoulder|low[-_ ]angle|"
    r"high[-_ ]angle|eye[-_ ]level|shot|framing|camera|holds?|static|steady|still|locked|fixed|"
    r"smooth|natural|balanced|composition|frame|with|and|on|of|the|a|an|character|characters|subjects?|,|\.|;|:|\s)+$",
    re.I,
)


def _camera(spec: dict, log: list) -> str:
    shot_intent = spec.get("shot_intent") or {}
    structured_move = str(spec.get("camera_movement") or "").strip().lower()
    raw_cam = str(spec.get("camera") or "")
    text = f"{structured_move} {raw_cam} {shot_intent.get('camera_movement') or ''} {shot_intent.get('movement_direction') or ''}".lower()
    moves = []
    for pattern, phrase in (
        (r"push[-_ ]?in|dolly[-_ ]?in|zoom[-_ ]?in", "pushes in with small amplitude at slow speed"),
        (r"pull[-_ ]?(?:out|back)|dolly[-_ ]?out|zoom[-_ ]?out", "pulls out with small amplitude at slow speed"),
        (r"(?:orbit|arc)(?:s|ing)?[-_ ]+left|counter[-_ ]?clockwise[-_ ]+(?:orbit|arc|roll)", "performs a gentle arc shot orbiting left around the subjects at slow speed"),
        (r"(?:orbit|arc)(?:s|ing)?[-_ ]+right|clockwise[-_ ]+(?:orbit|arc|roll)", "performs a gentle arc shot orbiting right around the subjects at slow speed"),
        (r"\borbit(?:s|ing)?\b|\barc[-_ ]?shot\b", "performs a gentle arc shot orbiting smoothly around the subjects at slow speed"),
        (r"pan(?:s|ning)?[-_ ]+left", "pans left at slow speed"),
        (r"pan(?:s|ning)?[-_ ]+right", "pans right at slow speed"),
        (r"(?:lateral|slow|subtle|gentle|smooth)[-_ ]+pan|\bpan(?:s|ning)?\b", "pans at slow speed"),
        (r"tracking|follow(?:s|ing)?[-_ ]+(?:shot|movement|cam|in)|truck(?:s|ing)?", "follows the movement in a tracking shot at slow speed"),
        (r"tilt(?:s|ing)?[-_ ]+up|pedestal[-_ ]?up", "tilts up at slow speed"),
        (r"tilt(?:s|ing)?[-_ ]+down|pedestal[-_ ]?down", "tilts down at slow speed"),
        (r"(?:gentle|subtle|soft|slight)?[-_ ]*hand[-_ ]?held|handheld[-_ ]?drift|shakes? slightly", "moves with a subtle gentle handheld drift for natural presence"),
    ):
        found = re.search(pattern, text)
        if found:
            moves.append((found.start(), phrase))
    if moves:
        return "The camera " + ", then ".join(p for _, p in sorted(moves)) + "."
    if structured_move == "static" or not raw_cam.strip() or _STATIC_ONLY_WORDS.match(raw_cam.strip()):
        return "The camera holds a static shot."
    cleaned = _clean(raw_cam, "camera", log)
    if cleaned:
        return " ".join(cleaned)
    return "The camera holds a static shot."


def _shot_size(spec: dict, count: int) -> str:
    shot_intent = spec.get("shot_intent") or {}
    size_field = str(spec.get("shot_size") or "").strip().lower()
    angle_field = str(spec.get("camera_angle") or "").strip().lower()
    text = f"{size_field} {angle_field} {spec.get('camera') or ''} {shot_intent.get('shot_size') or ''} {shot_intent.get('camera_angle') or ''}".lower()

    angle_prefix = ""
    if re.search(r"over[-_ ]the[-_ ]shoulder|over[-_ ]shoulder|over_the_shoulder|\bots\b", text):
        angle_prefix = "over-the-shoulder"
    elif re.search(r"low[-_ ]angle", text):
        angle_prefix = "low-angle"
    elif re.search(r"high[-_ ]angle", text):
        angle_prefix = "high-angle"

    core = None
    for pattern, phrase in (
        (r"medium[-_ ]?close[-_ ]?up|\bmcu\b|medium_close", "medium close-up"),
        (r"close[-_ ]?up|closeup", "close-up"),
        (r"medium[-_ ]?wide|medium[-_ ]?full|medium[-_ ]?long", "medium wide shot"),
        (r"two[-_ ]?shot", "medium two-shot" if count == 2 else "medium shot"),
        (r"wide|establishing|extreme[-_ ]wide", "wide shot"),
        (r"medium", "medium shot"),
    ):
        if re.search(pattern, text):
            core = phrase
            break

    if core is None:
        if angle_prefix == "over-the-shoulder":
            return "An over-the-shoulder shot"
        base = {0: "wide shot", 1: "medium shot", 2: "medium two-shot"}.get(count, "medium group shot")
        if angle_prefix:
            return f"A {angle_prefix} {base}"
        return f"A {base}"

    if angle_prefix == "over-the-shoulder":
        return f"An over-the-shoulder {core}" if core not in ("medium two-shot",) else "An over-the-shoulder shot"
    if angle_prefix:
        return f"A {angle_prefix} {core}"
    return f"A {core}"


def _resolve_blocking(spec: dict, inputs: dict, present: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    """Per character: ClipSpec blocking -> previous APPROVED Clip's end position -> scene default -> unstated."""
    authored = {b["speaker_key"]: b for b in (spec.get("blocking") or [])}
    previous = inputs.get("previous_blocking") or {}
    default = (inputs.get("scene") or {}).get("default_blocking") or {}
    blocking, source = {}, {}
    for char in present:
        key = char["speaker_key"]
        spatial = inputs.get("spatial_sides") or {}
        if key not in authored and spatial.get(key):
            blocking[key], source[key] = {"start": spatial[key], "end": spatial[key]}, "spatial_blocking"
            continue
        if key in authored:
            start = authored[key].get("start") or authored[key].get("end")
            blocking[key], source[key] = {"start": start, "end": authored[key].get("end") or start}, "clip_spec"
        elif previous.get(key):
            blocking[key], source[key] = {"start": previous[key], "end": previous[key]}, "previous_approved_clip"
        elif default.get(char["character_id"]):
            side = default[char["character_id"]]
            blocking[key], source[key] = {"start": side, "end": side}, "scene_default"
        else:
            source[key] = "unstated"
    return blocking, source


def compile_v31(spec: dict, inputs: dict) -> dict[str, Any]:
    """``inputs``: characters (registry), scene, mode, planned_frames, context_frames, previous_blocking,
    settings {numbering, allow_long_reference}, voice_seconds {speaker_key: seconds of the attached reference}."""
    log: list = []
    settings = inputs.get("settings") or {}
    version = inputs.get("compiler") or LEGACY_VERSION
    modern = version != LEGACY_VERSION
    leads = version in LEAD_VERSIONS and inputs["mode"] == "CONTINUE"
    mode = inputs["mode"]
    scene = inputs.get("scene")
    if not scene or not (scene.get("location") or "").strip():
        raise V31Error("SCENE_AUTHORITY_MISSING", "no scene with a location is assigned to this Clip")
    policy = scene.get("people_policy") or "cast_only"
    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    if policy == "empty" and turns:
        raise V31Error("SCENE_PEOPLE_POLICY_CONFLICT", "an empty scene cannot carry dialogue")
    is_empty_plate_mode = bool(inputs.get("empty_plate")) and not turns and not spec.get("intentional_vocal_events")
    registry = {c["speaker_key"]: c for c in inputs["characters"]}
    cut_to = inputs.get("cut_to")
    if cut_to and cut_to in registry:
        # speaker change rendered as a cut: only the speaker is framed, at the same place, with the same scene authority
        name = registry[cut_to]["name"]
        spec = {**spec, "present_subject_keys": [cut_to], "camera": "Medium close-up, camera holds static", "continuity": "",
                "actions": f"{name} stands at the same spot.", "ending_state": f"{name} rests at the same spot.",
                "blocking": [b for b in spec.get("blocking") or [] if b.get("speaker_key") == cut_to] or None}
    order = [c["speaker_key"] for c in inputs["characters"]]
    wanted = [] if is_empty_plate_mode else (spec.get("present_subject_keys") or [b["speaker_key"] for b in spec.get("bindings") or []])
    present_keys = [] if (policy == "empty" or is_empty_plate_mode) else [k for k in order if k in wanted]
    missing = [k for k in ([] if policy == "empty" else wanted) if k not in registry]
    if missing:
        raise V31Error("CHARACTER_AUTHORITY_MISSING", f"not in the character registry: {missing}")
    speakers = list(dict.fromkeys(t["speaker_key"] for t in turns))
    events = parse_vocal_events(list(spec.get("intentional_vocal_events") or []), inputs["characters"], present_keys) if modern else []
    speakers += [e["speaker_key"] for e in events if e["speaker_key"] not in speakers]
    speakers = list(dict.fromkeys(speakers))
    if modern and len(present_keys) > MAX_REF_IMAGES:
        raise V31Error("TOO_MANY_PICTURE_REFERENCES", f"the H3 node accepts at most {MAX_REF_IMAGES} reference images")
    if any(k not in present_keys for k in speakers):
        raise V31Error("SPEAKER_NOT_PRESENT", str(speakers))

    numbering = settings.get("numbering") or "speaking"
    if numbering == "roster":
        subject_order = list(present_keys)
        subject = {k: i for i, k in enumerate(subject_order, 1)}
        sx = {k: subject[k] for k in speakers}
        audio_keys = subject_order[: max(sx.values(), default=0)]
    else:
        subject_order = speakers + [k for k in present_keys if k not in speakers]
        subject = {k: i for i, k in enumerate(subject_order, 1)}
        sx = {k: i for i, k in enumerate(speakers, 1)}
        audio_keys = list(speakers)
    audio = {k: i for i, k in enumerate(audio_keys, 1)}
    if len(audio_keys) > 3:
        raise V31Error("TOO_MANY_VOICE_REFERENCES", "the H3 node accepts at most 3 reference audios")

    seconds = inputs.get("voice_seconds") or {}
    for key in audio_keys:
        if key not in seconds:
            raise V31Error("VOICE_REFERENCE_MISSING", registry[key]["name"])
    if audio_keys and not settings.get("allow_long_reference"):
        bad = {registry[k]["name"]: seconds[k] for k in audio_keys if not REF_MIN_SEC <= seconds[k] <= REF_MAX_SEC}
        total = sum(seconds[k] for k in audio_keys)
        if bad or total > REF_TOTAL_SEC:
            raise V31Error("VOICE_REFERENCE_DURATION", f"each 2-15 s and total <= 15 s; outside={bad} total={total:.2f}")

    is_new_scene_entry = bool(
        (inputs.get("transition_mode") == "NEW_SCENE_REESTABLISH" or spec.get("transition_mode") == "NEW_SCENE_REESTABLISH")
        and mode == "START"
        and not cut_to
    )
    shot_plan = spec.get("shot_plan") or "auto"
    resolved_plan = shot_plan if shot_plan != "auto" else ("cut" if len(speakers) > 1 else "single")
    frames = plan_frames(turns, mode, inputs.get("planned_frames") or 124, inputs.get("context_frames") or 22, len(events),
                         CONTEXT_LEAD if leads else 0.0, head_sec=NEW_SCENE_HEAD if is_new_scene_entry else HEAD)
    split_reasons = []
    turn_split = modern and len(speakers) > 1 and not settings.get("allow_multi_voice")
    if turn_split:
        split_reasons.append(f"turn_split: {len(speakers)} vocal characters, one voice per clip")
    if frames["over_length"]:
        split_reasons.append("duration_split: dialogue is longer than 141 frames" if modern else "dialogue is longer than 141 frames")
    if shot_plan == "split":
        split_reasons.append("ClipSpec asks for a split")
    groups: list[list[dict]] = []
    for turn in turns:
        if groups and groups[-1][-1]["speaker_key"] == turn["speaker_key"]:
            groups[-1].append(turn)
        else:
            groups.append([turn])
    if resolved_plan == "cut":
        if len(groups) - 1 > MAX_SPEAKER_CHANGES:
            split_reasons.append(f"{len(groups) - 1} speaker changes (more than {MAX_SPEAKER_CHANGES})")
        if any(word_count(t["text"]) * SEC_PER_WORD < MIN_TURN_SEC for t in turns):
            split_reasons.append(f"a line is estimated shorter than {MIN_TURN_SEC} s")

    present = [registry[k] for k in subject_order]
    env = len(subject_order) + 1 if inputs.get("scene_picture") else None
    if env and env > MAX_REF_IMAGES:
        raise V31Error("TOO_MANY_PICTURE_REFERENCES", f"the H3 node accepts at most {MAX_REF_IMAGES} reference images")
    scenic = (policy == "empty" or is_empty_plate_mode) and settings.get("empty_style") == "positive"
    absent = tuple(c["name"] for c in inputs["characters"] if c["speaker_key"] not in present_keys)

    def label(text: str) -> str:
        for key in subject_order:
            text = re.sub(rf"\b{re.escape(registry[key]['name'])}\b", f"<Subject {subject[key]}>", text, flags=re.I)
        return text

    def tag(key: str) -> str:
        return f"<Subject {subject[key]}>"

    blocking, blocking_source = _resolve_blocking(spec, inputs, present)

    definitions = [f"{tag(k)} is {registry[k]['name']}, {registry[k]['appearance']}, whose appearance comes from <Picture {subject[k]}>."
                   for k in subject_order]
    retention = [f"{tag(k)} (appears in [Shot 1]): fully_preserved - the identity, face, hair and clothing from <Picture {subject[k]}> are retained."
                 for k in subject_order]
    for key in audio_keys:
        token = f" (S{sx[key]})" if key in sx else ""
        definitions.append(f"<Audio {audio[key]}> is the voice-timbre reference for {tag(key)}{token}.")
        retention.append(f"<Audio {audio[key]}>: reference - its voice timbre guides the new dialogue of {tag(key)}, "
                         "using the timbre alone with newly written words.")

    if env:  # ref-en.txt: an environment is its own <Subject>, with its source picture cited in the definition
        featuring = "; ".join(p.strip().rstrip(".") for p in (scene["location"], scene.get("lighting") or "") if p.strip())
        shots_hint = "[Shot 1]"
        definitions.append(f"<Subject {env}> is the environment in <Picture {env}>, featuring {featuring}.")
        retention.append(f"<Subject {env}> (appears in {shots_hint}): fully_preserved - the layout, architecture, colors and light "
                         "of the environment are retained.")

    # style and scene authority
    style = _clean(spec.get("style") or "", "style", log)
    visual = (inputs.get("visual_style") or "").strip().rstrip(".")
    if visual:
        style = [f"The visual style is: {visual}."] + style
    place = f"The setting is {scene['location'].strip().rstrip('.')}"
    if scene.get("time_of_day"):
        place += f", {scene['time_of_day'].strip().rstrip('.')}"
    scene_lines = [_period(place)]
    for field in ("lighting", "landmarks"):
        scene_lines += _clean(scene.get(field) or "", f"scene.{field}", log)
    setting = _clean(spec.get("continuity") or "", "continuity", log, planning=True, speech=True, absent=absent)
    if env:
        scene_lines.append(f"The surroundings match <Subject {env}>.")

    # people policy, stated positively
    if scenic:
        people = "The surfaces, structures, sky and light of the setting fill the whole frame from the first frame to the last."
    elif policy == "empty":
        people = "Only the scenery fills the frame, and the location stays empty of people from the first frame to the last."
    elif policy == "extras_allowed":
        people = "A few distant passers-by may move through the far background while the main characters hold the foreground."
    else:
        people = ("Only " + " and ".join(tag(k) for k in subject_order) + (" occupy" if len(subject_order) > 1 else " occupies")
                  + " the scene.") if subject_order else "Only the scenery fills the frame."

    stand = [f"{tag(k)} " + (f"is {SIDES[blocking[k]['start']]}" if blocking[k]["start"] == blocking[k]["end"]
             else f"moves from the {blocking[k]['start']} to the {blocking[k]['end']} of the frame") + "."
             for k in subject_order if blocking.get(k) and blocking[k]["start"] in SIDES and blocking[k]["end"] in SIDES]
    prev_present = [k for k in (inputs.get("previous_present_keys") or []) if k in registry]
    entering = [k for k in subject_order if k not in prev_present] if prev_present else []
    existing = [k for k in subject_order if k in prev_present] if prev_present else []
    entrance_lines = []
    if mode == "CONTINUE" and entering:
        joined = " and ".join(tag(k) for k in existing)
        for k in entering:
            entrance_lines.append(
                f"{tag(k)} enters naturally from the side into the same setting, joining {joined}."
                if joined
                else f"{tag(k)} enters naturally into the same setting."
            )
    actions = _clean(spec.get("actions") or "", "actions", log, speech=bool(turns), absent=absent)
    if policy == "empty":
        actions = [a for a in actions if not a.lower().startswith("the camera")]

    def vocal(event: dict) -> list[str]:
        key = event["speaker_key"]
        others = [k for k in subject_order if k != key]
        out = [f"{tag(key)} (S{sx[key]}), {registry[key]['marker']}, {VOCAL_EVENTS[event['kind']][1]} in the voice timbre of <Audio {audio[key]}>."]
        if others:
            out.append(f"{' and '.join(tag(o) for o in others)} watches with lips gently closed and a warm reaction in the eyes.")
        return out

    cont_same = bool(turns) and bool(inputs.get("continuation_next_same_speaker") or spec.get("continuation_next_same_speaker"))

    def line(turn: dict, previous: str | None, *, is_final_turn: bool = False) -> list[str]:
        key = turn["speaker_key"]
        char = registry[key]
        others = [k for k in subject_order if k != key]
        text = turn["text"].strip()
        if text[-1:].isalnum():
            text += "."
        manner = DELIVERY.get(turn.get("delivery_intent") or "", "")
        verb = "replies" if previous not in (None, key) else "says"
        out = [f"{tag(key)} (S{sx[key]}), {char['marker']}, {verb}{' ' + manner if manner else ''} in the voice timbre of "
               f"<Audio {audio[key]}>, <d>[{turn.get('language') or 'English'}] {text}</d>"]
        if cont_same and is_final_turn:
            target = tag(others[0]) if others else "the listener"
            closing = f"{tag(key)} maintains natural speaking momentum toward {target}."
        else:
            closing = f"{tag(key)} closes {char['possessive']} lips"
            closing += (f" and keeps {char['possessive']} eyes on {tag(others[0])}." if others and resolved_plan != "cut"
                        else " and holds a calm, quiet expression.")
        out.append(closing)
        if others and resolved_plan != "cut":
            out.append(f"{' and '.join(tag(o) for o in others)} listens with lips gently closed and a small attentive reaction in the eyes and brows.")
        return out

    size = "A medium close-up" if cut_to else "A wide establishing shot" if scenic else _shot_size(spec, len(present))
    framed = " and ".join(tag(k) for k in subject_order) or (f"<Subject {env}>" if env else "the location")
    if scenic:
        framed = "the architecture, ground and sky of " + (f"<Subject {env}>" if env else "the location")
    head = [_period(f"{size} frames {framed}")]
    cut_line = ["The camera cuts cleanly into this framing."] if (mode == "START" and spec.get("shot_plan") == "cut" and len(groups) == 1 and not cut_to) else []
    head += [people, *stand, *entrance_lines, *[label(s) for s in setting], *cut_line, _camera(spec, log), *[label(a) for a in actions]]
    cuts: list[dict[str, Any]] = []
    shots: list[list[str]] = [head]
    previous: str | None = None
    if resolved_plan == "cut" and len(groups) > 1:
        offset = (inputs.get("context_frames") or 22) / FPS if mode == "CONTINUE" else 0.0
        elapsed = offset + HEAD
        for index, group in enumerate(groups):
            key = group[0]["speaker_key"]
            if index:
                at = round(elapsed - BREATH / 2, 3)
                cuts.append({"shot": index + 1, "at_seconds": at, "speaker_key": key})
                shots.append([f"At {timestamp(at)}, the camera cuts to a medium close-up of {tag(key)}, who is the main subject of this shot."]
                             + ([f"{tag(key)} is {SIDES[blocking[key]['end']]}."] if blocking.get(key) and blocking[key]["end"] in SIDES else []))
            else:
                shots[0].append(f"{tag(key)} is the main subject of this shot.")
            for turn in group:
                shots[-1] += line(turn, previous, is_final_turn=(turns and turn is turns[-1]))
                previous = key
                elapsed += word_count(turn["text"]) * SEC_PER_WORD + BREATH
    else:
        for event in (e for e in events if not e["after"]):
            shots[0] += vocal(event)
        if leads and turns and settings.get("lead_style") == "breath":
            first = turns[0]["speaker_key"]
            other = next((k for k in subject_order if k != first), None)
            toward = f"looks toward {tag(other)}" if other else "gazes ahead"
            shots[0].append(f"{tag(first)} first draws a soft breath and {toward} for a brief moment.")
        elif is_new_scene_entry and turns:
            first = turns[0]["speaker_key"]
            other = next((k for k in subject_order if k != first), None)
            toward = f"looks toward {tag(other)}" if other else "gazes calmly ahead"
            shots[0].append(f"{tag(first)} calmly takes a moment in the frame and {toward} before speaking.")
        for turn in turns:
            shots[0] += line(turn, previous, is_final_turn=(turn is turns[-1]))
            previous = turn["speaker_key"]
    for event in (e for e in events if e["after"] or (resolved_plan == "cut" and len(groups) > 1)):
        shots[-1] += vocal(event)
    if not turns and not events and subject_order:
        who = " and ".join(tag(k) for k in subject_order)
        shots[0].append(f"{who} {'keep their' if len(present) > 1 else 'keeps ' + present[0]['possessive']} lips gently closed and "
                        "expresses everything through eyes, posture and movement.")

    ending = _clean(spec.get("ending_state") or "", "ending_state", log, speech=bool(turns), absent=absent)
    ending = [label(e) for e in ending]
    if scenic:
        ending = [e for e in ending if "empty" not in e.lower()] + ["The final frame holds on the structures, sky and light of the setting."]
    elif policy == "empty":
        ending.append("The final frame shows only the location itself: scenery, sky and light.")
    elif subject_order:
        if cont_same and turns:
            ending.append(f"The shot ends with {tag(turns[-1]['speaker_key'])} maintaining natural speaking momentum toward the listener.")
        else:
            ending.append("The shot ends on " + " and ".join(tag(k) for k in subject_order) + " at rest with mouths closed.")
    shots[-1] += ending

    narrative = " ".join(f"[Shot {n}] " + " ".join(parts) for n, parts in enumerate(shots, 1))

    soundscape = _clean(spec.get("audio") or "", "audio", log, planning=True, speech=True)
    soundscape += [s for s in _clean(scene.get("ambience") or "", "scene.ambience", log, planning=True, speech=True) if s not in soundscape]
    if not soundscape:
        raise V31Error("AMBIENCE_AUTHORITY_MISSING", "neither the ClipSpec nor the scene gives usable ambience")

    task = "[reference generation + audio reference]" if audio_keys else "[reference generation]"
    count = "one continuous shot" if len(shots) == 1 else f"{len(shots)} shots"
    summary = f"{task} The target video is {count} of {' and '.join(tag(k) for k in subject_order) or (f'<Subject {env}>' if env else 'the location')}."
    if env and subject_order:
        summary += f" It takes the surroundings from <Subject {env}>."
    if turns:
        summary += (" It uses " + " and ".join(f"<Audio {audio[k]}>" for k in speakers)
                    + " as voice-timbre reference for the spoken English dialogue.")

    description = " ".join(style + scene_lines)
    empty_plate = bool(inputs.get("empty_plate")) and scenic and not turns and not events
    if empty_plate:
        body = " ".join([
            "Opening cleanly from the initial frame and continuing in one wide establishing shot:",
            *style, *scene_lines,
            "Only the scenery fills the frame, and the location stays empty of people from the first frame to the last.",
            *setting, _camera(spec, log), *actions, *ending,
        ])
        prompt = "\n".join([
            "integrated_multimodal_description:", body, "",
            "overall_soundscape:", " ".join(soundscape), "",
            "non_diegetic_music:", "None",
        ])
    else:
        prompt = "\n".join([
            "subject_definitions:", *(definitions or ["N/A"]), "",
            "summary:", summary, "",
            "retention_analysis:", *(retention or ["N/A"]), "",
            "detailed_description:", description, narrative, "",
            "overall_soundscape:", " ".join(soundscape), "",
            "non_diegetic_music:", "N/A",
        ])
    return {
        "compiler_version": version,
        "context_lead_sec": round(inputs.get("context_frames", 22) / FPS + CONTEXT_LEAD, 3) if leads else None,
        "visual_style": visual or None,
        "turn_split": turn_split,
        "continuation_next_same_speaker": cont_same,
        "vocal_events": [{**e, "phrase": VOCAL_EVENTS[e["kind"]][1]} for e in events],
        "prompt": prompt,
        "mode": mode,
        "frames": frames["frames"],
        "content_seconds": frames["content_seconds"],
        "split_required": bool(split_reasons),
        "split_reasons": split_reasons,
        "shot_plan": resolved_plan,
        "shot_count": len(shots),
        "cuts": cuts,
        "voice_qc_required": resolved_plan == "continuous_two_shot" and len(speakers) > 1,
        "empty_scene": policy == "empty" or empty_plate,
        "empty_plate": empty_plate,
        "environment": {"subject": env, "picture_slot": env, "ref_image_input": f"ref_images.ref_image_{env - 1}"} if env else None,
        "cut_to": cut_to,
        "scene_id": scene.get("scene_id"),
        "numbering": numbering,
        "bindings": [
            {"character_id": registry[k]["character_id"], "speaker_key": k, "subject": subject[k], "sx": sx.get(k),
             "audio": audio.get(k), "picture_slot": subject[k],
             "ref_image_input": f"ref_images.ref_image_{subject[k] - 1}",
             "ref_audio_input": f"ref_audios.ref_audio_{audio[k] - 1}" if k in audio else None}
            for k in subject_order
        ],
        "blocking": blocking,
        "blocking_source": blocking_source,
        "end_blocking": {k: v["end"] for k, v in blocking.items()},
        "log": log,
    }
