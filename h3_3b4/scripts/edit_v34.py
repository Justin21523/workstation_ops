import pathlib
S = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b4/overlay/src/h3_studio")


def sub(rel, old, new, count=1):
    p = S / rel
    text = p.read_text()
    assert text.count(old) == count, (rel, old[:70], text.count(old))
    p.write_text(text.replace(old, new))


C = "planning/h3_prompt_v3/compiler.py"
sub(C, 'COMPILER_VERSION = "r5-v3.3"', 'COMPILER_VERSION = "r5-v3.4"')
sub(C, 'VERSIONS = (LEGACY_VERSION, "r5-v3.2", COMPILER_VERSION)', 'VERSIONS = (LEGACY_VERSION, "r5-v3.2", "r5-v3.3", COMPILER_VERSION)\nLEAD_VERSIONS = ("r5-v3.3", COMPILER_VERSION)')
sub(C, 'leads = version == COMPILER_VERSION and inputs["mode"] == "CONTINUE"', 'leads = version in LEAD_VERSIONS and inputs["mode"] == "CONTINUE"')
sub(C, '''    registry = {c["speaker_key"]: c for c in inputs["characters"]}
''', '''    registry = {c["speaker_key"]: c for c in inputs["characters"]}
    cut_to = inputs.get("cut_to")
    if cut_to and cut_to in registry:
        # speaker change rendered as a cut: only the speaker is framed, at the same place, with the same scene authority
        name = registry[cut_to]["name"]
        spec = {**spec, "present_subject_keys": [cut_to], "camera": "Medium close-up, camera holds static", "continuity": "",
                "actions": f"{name} stands at the same spot.", "ending_state": f"{name} rests at the same spot.",
                "blocking": [b for b in spec.get("blocking") or [] if b.get("speaker_key") == cut_to] or None}
''')
sub(C, '''    present = [registry[k] for k in subject_order]
''', '''    present = [registry[k] for k in subject_order]
    env = len(subject_order) + 1 if inputs.get("scene_picture") else None
    if env and env > MAX_REF_IMAGES:
        raise V31Error("TOO_MANY_PICTURE_REFERENCES", f"the H3 node accepts at most {MAX_REF_IMAGES} reference images")
    scenic = policy == "empty" and settings.get("empty_style") == "positive"
''')
sub(C, '''    # style and scene authority
''', '''    if env:  # ref-en.txt: an environment is its own <Subject>, with its source picture cited in the definition
        featuring = "; ".join(p.strip().rstrip(".") for p in (scene["location"], scene.get("lighting") or "") if p.strip())
        shots_hint = "[Shot 1]"
        definitions.append(f"<Subject {env}> is the environment in <Picture {env}>, featuring {featuring}.")
        retention.append(f"<Subject {env}> (appears in {shots_hint}): fully_preserved - the layout, architecture, colors and light "
                         "of the environment are retained.")

    # style and scene authority
''')
sub(C, '''    setting = _clean(spec.get("continuity") or "", "continuity", log, planning=True, speech=True, absent=absent)
''', '''    setting = _clean(spec.get("continuity") or "", "continuity", log, planning=True, speech=True, absent=absent)
    if env:
        scene_lines.append(f"The surroundings match <Subject {env}>.")
''')
sub(C, '''    if policy == "empty":
        people = "Only the scenery fills the frame, and the location stays empty of people from the first frame to the last."
''', '''    if scenic:
        people = "The surfaces, structures, sky and light of the setting fill the whole frame from the first frame to the last."
    elif policy == "empty":
        people = "Only the scenery fills the frame, and the location stays empty of people from the first frame to the last."
''')
sub(C, '''    head = [_period(f"{_shot_size(spec, len(present))} frames " + (" and ".join(tag(k) for k in subject_order) or "the location"))]
''', '''    size = "A medium close-up" if cut_to else _shot_size(spec, len(present))
    framed = " and ".join(tag(k) for k in subject_order) or (f"<Subject {env}>" if env else "the location")
    if scenic:
        framed = "the architecture, ground and sky of " + (f"<Subject {env}>" if env else "the location")
    head = [_period(f"{size} frames {framed}")]
''')
sub(C, '''    if policy == "empty":
        ending.append("The final frame shows only the location itself: scenery, sky and light.")
''', '''    if scenic:
        ending = [e for e in ending if "empty" not in e.lower()] + ["The final frame holds on the structures, sky and light of the setting."]
    elif policy == "empty":
        ending.append("The final frame shows only the location itself: scenery, sky and light.")
''')
sub(C, '''    summary = f"{task} The target video is {count} of {' and '.join(tag(k) for k in subject_order) or 'the location'}."
''', '''    summary = f"{task} The target video is {count} of {' and '.join(tag(k) for k in subject_order) or (f'<Subject {env}>' if env else 'the location')}."
    if env and subject_order:
        summary += f" It takes the surroundings from <Subject {env}>."
''')
sub(C, '''        "empty_scene": policy == "empty",
''', '''        "empty_scene": policy == "empty",
        "environment": {"subject": env, "picture_slot": env, "ref_image_input": f"ref_images.ref_image_{env - 1}"} if env else None,
        "cut_to": cut_to,
''')

A = "planning/h3_prompt_v3/apply.py"
sub(A, '"lead_style": settings.get("lead_style") or "breath"},', '"lead_style": settings.get("lead_style") or "budget",\n                     "empty_style": settings.get("empty_style") or "negative"},')
sub(A, '    return inputs, {c.speaker_key: c for c in characters}, voices\n', '''    if scene.reference_image_enabled and scene.reference_image_id:
        picture = session.get(Reference, scene.reference_image_id)
        if picture is None:
            raise V31Error("SCENE_REFERENCE_MISSING", scene.scene_id)
        inputs["scene_picture"] = {"reference_id": str(picture.id), "checksum": picture.checksum}
    return inputs, {c.speaker_key: c for c in characters}, voices
''')
sub(A, '''    inputs["spatial_sides"] = spatial_sides(spec)
    compiled''', '''    inputs["spatial_sides"] = spatial_sides(spec)
    plan = session.get(ClipTurnPlan, clip.id)
    if not continues and plan is not None and plan.segment_index > 1 and plan.reason == "turn_split" and plan.speaker_key:
        inputs["cut_to"] = plan.speaker_key
    compiled''')
sub(A, '''    for b in sorted((b for b in compiled["bindings"] if b["audio"]), key=lambda item: item["audio"]):''', '''    if compiled.get("environment"):
        picture = session.get(Reference, uuid.UUID(inputs["scene_picture"]["reference_id"]))
        new_refs.append(ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=compiled["environment"]["picture_slot"], input_path=picture.managed_path,
            reference_id=str(picture.id), reference_version=picture.version, checksum=picture.checksum, role="SCENE"))
    for b in sorted((b for b in compiled["bindings"] if b["audio"]), key=lambda item: item["audio"]):''')
sub(A, '''    ClipPromptRevision,
    EpisodePromptSetting,''', '''    ClipPromptRevision,
    ClipTurnPlan,
    EpisodePromptSetting,''')
sub(A, 'from h3_studio.planning.h3_prompt_v3.coverage import check_v31\n', 'from h3_studio.planning.h3_prompt_v3.coverage import check_v31\nfrom h3_studio.workflows.injector import ReferenceInjection\n')

T = "planning/h3_prompt_v3/turns.py"
sub(T, '''def expand_spec(spec: dict, characters: list[dict]) -> list[dict[str, Any]]:''', '''DEFAULT_SWITCH = "legacy"


def resolve_switch(mode: str | None, words: int) -> str:
    """How a change of speaker is joined: "legacy" (22 picture / 5 sound), "short" (5 / 5) or "start" (cut)."""
    mode = mode or "auto"
    return DEFAULT_SWITCH if mode == "auto" else mode


def expand_spec(spec: dict, characters: list[dict], switch_mode: str | None = None) -> list[dict[str, Any]]:''')
sub(T, '''        else:
            role = "CONTINUE" if chunks[index - 1]["speaker"] == chunk["speaker"] else "SPEAKER_FIX"
''', '''        elif chunks[index - 1]["speaker"] == chunk["speaker"]:
            role = "CONTINUE"
        else:
            words = sum(len(t["text"].split()) for t in chunk["turns"])
            role = "START" if resolve_switch(switch_mode, words) == "start" else "SPEAKER_FIX"
''')

E = "planning/h3_prompt_v3/expansion.py"
sub(E, "from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, PromptCharacter\n", "from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, EpisodePromptSetting, PromptCharacter\n")
sub(E, "from h3_studio.planning.h3_prompt_v3.turns import expand_spec\n", "from h3_studio.planning.h3_prompt_v3.turns import expand_spec, resolve_switch\n")
sub(E, '''def expand_clip(session''', '''def switch_mode(session: Session, episode_id: uuid.UUID) -> str:
    setting = session.get(EpisodePromptSetting, episode_id)
    return str(((setting.options_json if setting else None) or {}).get("switch_mode") or "auto")


def join_plan(session: Session, plan: ClipTurnPlan | None) -> tuple[str | None, int | None]:
    """(role, video context) of a stored segment under the Episode's current switch option.

    Only a change of speaker is affected; the first segment and same-speaker continuations keep their stored role.
    A video context of None means the workflow default."""
    if plan is None or plan.segment_index <= 1:
        return None, None
    previous = session.scalar(select(ClipTurnPlan).where(ClipTurnPlan.group_id == plan.group_id,
                                                         ClipTurnPlan.segment_index == plan.segment_index - 1))
    if plan.reason != "turn_split" or previous is None or previous.speaker_key == plan.speaker_key:
        return plan.workflow_role, None
    mode = switch_mode(session, plan.episode_id)
    if mode == "auto" and plan.workflow_role == "START":
        return "START", None
    words = sum(len(t["text"].split()) for t in plan.spec_json.get("dialogue_turns") or [])
    choice = resolve_switch(mode, words)
    if choice == "start":
        return "START", None
    return "SPEAKER_FIX", 5 if choice == "short" else None


def expand_clip(session''')
sub(E, "segments = expand_spec(spec, characters)", "segments = expand_spec(spec, characters, switch_mode(session, clip.episode_id))")

P = "api/routes/planning.py"
sub(P, "from h3_studio.planning.h3_prompt_v3.expansion import expand_clip, turn_plan\n", "from h3_studio.planning.h3_prompt_v3.expansion import expand_clip, join_plan, turn_plan\n")
# autopilot-style route
sub(P, '''                    stored = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
                    if stored is not None:''', '''                    stored = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
                    joined_role, joined_context = join_plan(session, stored)
                    if stored is not None:''')
sub(P, '''                        if stored.segment_index > 1 and stored.workflow_role == "SPEAKER_FIX":
                            selection''', '''                        if joined_role == "SPEAKER_FIX":
                            selection''')
sub(P, "                            video_context=payload.video_context,\n", "                            video_context=payload.video_context or joined_context,\n")
sub(P, '''                    if stored is not None and stored.segment_index > 1 and stored.workflow_role == "SPEAKER_FIX":
                        generation_request''', '''                    if joined_role == "SPEAKER_FIX":
                        generation_request''')
# manual prepare route
sub(P, '''            segment_role = segment.workflow_role if segment is not None and segment.segment_index > 1 else None
''', '''            segment_role, segment_context = join_plan(session, segment)
''')
S_ = (S / P).read_text()
marker = "segment_role, segment_context = join_plan(session, segment)"
head, tail = S_.split(marker)
assert tail.count("video_context=payload.video_context,") == 1, tail.count("video_context=payload.video_context,")
tail = tail.replace("video_context=payload.video_context,", "video_context=payload.video_context or segment_context,")
(S / P).write_text(head + marker + tail)

G = "production/candidate_generation.py"
sub(G, '''        if video_context != 22:
            raise''', '''        short_switch = (video_context == 5 and audio_context == 5 and bool(request.quality_gate_json.get("v31"))
                        and request.retry_action is RetryAction.SPEAKER_FIX_5CTX)
        if video_context != 22 and not short_switch:
            raise''')
sub(G, 'new_frames = frames - int(runtime_geometry.get("video_context_frames") or 0)', 'context = request.video_context or int(runtime_geometry.get("video_context_frames") or 0)\n        new_frames = frames - (context if runtime_geometry.get("video_context_frames") else 0)\n        if runtime_geometry.get("video_context_frames"):\n            runtime_geometry["video_context_frames"] = context')

sub("production/candidate_retry.py", "video_context, audio_context = 22, 5\n", "video_context, audio_context = (5 if parent.video_context == 5 else 22), 5\n")

R = "api/routes/prompt_v3.py"
sub(R, 'lead_style: Literal["budget", "breath"] = "breath"   # r5-v3.3: how a context Clip waits for its context head', '''lead_style: Literal["budget", "breath"] = "budget"   # how a context Clip waits for its context head
    switch_mode: Literal["auto", "legacy", "short", "start"] = "auto"   # how a change of speaker is joined
    empty_style: Literal["negative", "positive"] = "negative"   # how an empty scene is described''')

sub("core/config.py", "    assembly_speech_post_sec: float = Field(default=0.35, ge=0, le=2)\n", "    assembly_speech_post_sec: float = Field(default=0.35, ge=0, le=2)\n    assembly_turn_gap_sec: float = Field(default=0.25, ge=0.05, le=1)   # silence between two different speakers\n")

X = "production/episode_assembly.py"
sub(X, '''                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),
                                      "removed_head_sec": round(start, 3), "removed_tail_sec": round(duration - end, 3)}
''', '''                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),
                                      "removed_head_sec": round(start, 3), "removed_tail_sec": round(duration - end, 3)}
                turns = (candidate.clip_spec_json or {}).get("dialogue_turns") or []
                if turns:
                    media_item["speech"] = {"in": window.speech_in, "out": window.speech_out,
                                            "words": [[w["start"], w["end"]] for w in window.words_json or []],
                                            "first": turns[0].get("speaker_key"), "last": turns[-1].get("speaker_key")}
''')
sub(X, '''    for previous, current in itertools.pairwise(voices):
        if (''', '''    _tighten_speaker_changes(media, settings.assembly_turn_gap_sec)
    for previous, current in itertools.pairwise(voices):
        if (''')
sub(X, '''def _level_and_crossfade(''', '''def _tighten_speaker_changes(media: list[dict[str, Any]], gap: float) -> None:
    """Where the speaker changes, keep ``gap`` seconds between the last word and the next first word."""
    before = round(gap / 3, 3)
    for previous, current in itertools.pairwise(media):
        a, b = previous.get("speech"), current.get("speech")
        if not a or not b or a["last"] == b["first"]:
            continue
        trim, duration = previous["trim"], float(previous["duration_sec"])
        trim["end_sec"] = round(min(a["out"] + gap - before, duration), 3)
        trim["removed_tail_sec"] = round(duration - trim["end_sec"], 3)
        current["trim"]["start_sec"] = current["trim"]["removed_head_sec"] = round(max(b["in"] - before, 0.0), 3)


def _speech_lufs(path: Path, words: list[list[float]]) -> float | None:
    """Loudness of the spoken parts only (room sound between and around the words is left out)."""
    spans: list[list[float]] = []
    for start, end in words:
        if spans and start - spans[-1][1] <= 0.2:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    total = sum(end - start for start, end in spans)
    if total <= 0.05:
        return None
    keep = "+".join(f"between(t,{start:.3f},{end:.3f})" for start, end in spans)
    # short replies are repeated up to 2 s so the 400 ms measurement blocks are filled with speech
    chain = (f"aresample=48000,aselect='{keep}',asetpts=N/SR/TB,aloop=loop=-1:size={int(total * 48000)},"
             f"atrim=0:{max(total, 2.0):.3f},ebur128=framelog=quiet")
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", chain, "-f", "null", "-"],
                          capture_output=True, text=True, timeout=300, check=False)
    found = re.findall(r"I:\\s+(-?[\\d.]+) LUFS", done.stderr)
    return float(found[-1]) if found and float(found[-1]) > -69.0 else None


def _level_and_crossfade(''')
sub(X, '''        loudness = _integrated_lufs(part)
        gain''', '''        loudness = _speech_lufs(Path(item["path"]), item["speech"]["words"]) if item.get("speech") else None
        if loudness is None:
            loudness = _integrated_lufs(part)
        gain''')
sub(X, '''        item["leveling"] = {"input_lufs": loudness, "gain_db": round(gain, 2)}''', '''        item["leveling"] = {"input_lufs": loudness, "gain_db": round(gain, 2), "gated": "speech" if item.get("speech") else "whole"}''')
print("edited")
