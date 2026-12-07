"""Opt-in bridge between the existing candidate pipeline and the r5-v3.1 compiler.

``maybe_apply_v31`` returns the SAME request object unless the Episode switch is "v3" or the Clip has a recompiled
prompt revision, so the default path is untouched. Registry data is frozen into ``quality_gate_json["v31_inputs"]``;
the submission contract recompiles from that plus the ClipSpec and compares hashes.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from dataclasses import replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.core.config import get_settings
from h3_studio.db.models import (
    Candidate,
    Clip,
    ClipPromptRevision,
    ClipTurnPlan,
    EpisodePromptSetting,
    Project,
    PromptCharacter,
    PromptScene,
    Reference,
    VoiceProfile,
    WorkflowProfile,
)
from h3_studio.domain.enums import ClipStatus, ReferenceSlotKind, SceneTransitionMode, WorkflowMode, WorkflowRole
from h3_studio.domain.state_machine import assert_clip_transition
from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult
from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error, compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.workflows.injector import ReferenceInjection

TEMPLATE_FRAMES = 124
OVERRIDE_FIELDS = ("scene_id", "blocking", "shot_plan", "shot_size", "camera_angle", "camera_movement", "transition_style")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _active_revision(session: Session, clip_id: uuid.UUID) -> ClipPromptRevision | None:
    return session.scalar(select(ClipPromptRevision)
                          .where(ClipPromptRevision.clip_id == clip_id, ClipPromptRevision.active.is_(True))
                          .order_by(ClipPromptRevision.revision.desc()).limit(1))


def episode_compiler(session: Session, episode_id: uuid.UUID) -> str:
    row = session.get(EpisodePromptSetting, episode_id)
    return row.prompt_compiler if row else get_settings().prompt_compiler


def _audio_seconds(reference: Reference) -> float:
    path = get_settings().resolved_project_root / str(reference.managed_path)
    done = subprocess.run([get_settings().ffprobe_path, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                           str(path)], capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise V31Error("VOICE_REFERENCE_UNREADABLE", reference.key)
    return round(float(done.stdout.strip()), 3)


def _previous_blocking(session: Session, clip: Clip) -> dict[str, str]:
    if clip.clip_index <= 1:
        return {}
    previous = session.scalar(select(Clip).where(Clip.episode_id == clip.episode_id, Clip.clip_index == clip.clip_index - 1))
    if previous is None or previous.canonical_candidate_id is None:
        return {}
    candidate = session.get(Candidate, previous.canonical_candidate_id)
    compiled = ((candidate.qc_review_json or {}) if candidate else {}).get("v31") or {}
    return dict(compiled.get("end_blocking") or {})


def _previous_present_keys(session: Session, clip: Clip) -> list[str]:
    if clip.clip_index <= 1:
        return []
    previous = session.scalar(select(Clip).where(Clip.episode_id == clip.episode_id, Clip.clip_index == clip.clip_index - 1))
    if previous is None or previous.canonical_candidate_id is None:
        return []
    candidate = session.get(Candidate, previous.canonical_candidate_id)
    spec = (candidate.clip_spec_json or {}) if candidate else {}
    keys = spec.get("present_subject_keys") or [b.get("speaker_key") for b in (spec.get("bindings") or []) if b.get("speaker_key")]
    return [str(k) for k in keys if k]


def _is_empty_plate_spec(scene: PromptScene, spec: dict, request_refs: tuple[Any, ...] = ()) -> bool:
    if spec.get("dialogue_turns") or spec.get("intentional_vocal_events"):
        return False
    if scene.people_policy == "empty":
        return True
    if scene.empty_plate_reference_id is None:
        return False
    if any(getattr(r, "role", None) == "EMPTY_PLATE" for r in request_refs):
        return True
    if not spec.get("present_subject_keys"):
        return True
    ending = spec.get("planned_ending_state")
    if isinstance(ending, dict) and not (ending.get("character_states") or {}):
        return True
    return False


def build_inputs(session: Session, clip: Clip, spec: dict, *, mode: str, context_frames: int,
                 scene_override: str | None = None) -> tuple[dict, dict[str, PromptCharacter], dict[str, Reference]]:
    """Resolve registry authority for one Clip into the frozen compiler inputs."""
    episode = clip.episode
    setting = session.get(EpisodePromptSetting, episode.id)
    settings = dict((setting.options_json if setting else None) or {})
    characters = list(session.scalars(select(PromptCharacter).where(PromptCharacter.project_id == episode.project_id)
                                      .order_by(PromptCharacter.speaker_key)))
    scene_key = scene_override or spec.get("scene_id") or (setting.default_scene_id if setting else None)
    scene = session.scalar(select(PromptScene).where(PromptScene.project_id == episode.project_id,
                                                     PromptScene.scene_id == scene_key)) if scene_key else None
    if scene is None:
        raise V31Error("SCENE_AUTHORITY_MISSING", f"scene_id={scene_key!r}")
    source = settings.get("reference_audio") or "profile"
    use_original = source == "original"
    voices: dict[str, Reference] = {}
    profiles: dict[str, dict] = {}
    for char in characters:
        ref_id = char.original_audio_reference_id if use_original else char.derived_audio_reference_id
        if source == "profile":
            profile = session.scalar(select(VoiceProfile).where(
                VoiceProfile.project_id == episode.project_id, VoiceProfile.character_id == char.character_id,
                VoiceProfile.active.is_(True)))
            if profile is not None:
                ref_id = profile.generation_reference_id
                profiles[char.speaker_key] = {"id": str(profile.id), "version": profile.version, "grade": profile.grade}
        reference = session.get(Reference, ref_id) if ref_id else None
        if reference is not None:
            voices[char.speaker_key] = reference
    plan = session.get(ClipTurnPlan, clip.id)
    next_plan = (
        session.scalar(
            select(ClipTurnPlan).where(
                ClipTurnPlan.group_id == plan.group_id,
                ClipTurnPlan.segment_index == plan.segment_index + 1,
            )
        )
        if plan is not None
        else None
    )
    next_same = bool(spec.get("continuation_next_same_speaker")) or bool(
        plan is not None
        and next_plan is not None
        and plan.speaker_key
        and next_plan.speaker_key == plan.speaker_key
    )
    plan_snap = dict(getattr(clip, "planning_snapshot_json", None) or {})
    is_new_scene_entry = mode == "START" and (
        plan_snap.get("transition_mode") == SceneTransitionMode.NEW_SCENE_REESTABLISH.value
        or clip.clip_index > 1
        or spec.get("transition_style") is not None
    )
    inputs = {
        "characters": [
            {"character_id": c.character_id, "speaker_key": c.speaker_key, "name": c.display_name, "possessive": c.possessive,
             "appearance": c.appearance_text, "marker": c.identity_marker, "appearance_status": c.appearance_status}
            for c in characters
        ],
        "scene": {"scene_id": scene.scene_id, "location": scene.location, "time_of_day": scene.time_of_day,
                  "lighting": scene.lighting, "landmarks": scene.landmarks, "ambience": scene.ambience,
                  "people_policy": scene.people_policy, "default_blocking": dict(scene.default_blocking_json or {})},
        "compiler": COMPILER_VERSION,
        "voice_profiles": profiles,
        "mode": mode,
        **({"transition_mode": SceneTransitionMode.NEW_SCENE_REESTABLISH.value} if is_new_scene_entry else {}),
        "planned_frames": TEMPLATE_FRAMES,
        "context_frames": context_frames,
        "continuation_next_same_speaker": next_same,
        "previous_blocking": _previous_blocking(session, clip),
        "previous_present_keys": _previous_present_keys(session, clip),
        "settings": {"numbering": settings.get("numbering") or "speaking", "allow_long_reference": use_original or bool(settings.get("allow_multi_voice")),
                     "allow_multi_voice": bool(settings.get("allow_multi_voice")),
                     "lead_style": settings.get("lead_style") or "budget",
                     "empty_style": settings.get("empty_style") or "positive"},
        "voice_seconds": {k: _audio_seconds(v) for k, v in voices.items()},
    }
    project = session.get(Project, episode.project_id)
    visual = str(((project.settings_json or {}).get("visual_style") or {}).get("text") or "").strip() if project else ""
    if visual:
        inputs["visual_style"] = visual
    if _is_empty_plate_spec(scene, spec) and scene.empty_plate_reference_id is not None:
        plate = session.get(Reference, scene.empty_plate_reference_id)
        if plate is None:
            raise V31Error("EMPTY_PLATE_REFERENCE_MISSING", scene.scene_id)
        inputs["empty_plate"] = {"reference_id": str(plate.id), "checksum": plate.checksum}
    elif scene.reference_image_enabled and scene.reference_image_id:
        picture = session.get(Reference, scene.reference_image_id)
        if picture is None:
            raise V31Error("SCENE_REFERENCE_MISSING", scene.scene_id)
        inputs["scene_picture"] = {"reference_id": str(picture.id), "checksum": picture.checksum}
    return inputs, {c.speaker_key: c for c in characters}, voices


def resolve_empty_plate_route(
    session: Session,
    clip: Clip,
    spec: dict,
    *,
    settings: Any = None,
) -> tuple[WorkflowProfile, Reference] | None:
    """When an empty v3 Clip uses FL2VA I2V, resolve or auto-generate the scene plate & profile."""
    if not uses_v31(session, clip.id):
        return None
    if spec.get("dialogue_turns") or spec.get("intentional_vocal_events"):
        return None
    ep_setting = session.get(EpisodePromptSetting, clip.episode_id)
    scene_key = spec.get("scene_id") or (ep_setting.default_scene_id if ep_setting else None)
    if not scene_key:
        return None
    scene = session.scalar(
        select(PromptScene).where(PromptScene.project_id == clip.episode.project_id, PromptScene.scene_id == scene_key)
    )
    if scene is None or not _is_empty_plate_spec(scene, spec):
        return None
    from h3_studio.planning.h3_prompt_v3.empty_plate import ensure_empty_plate_reference
    from h3_studio.workflows.registry import ensure_empty_fl2va_profile

    plate_ref = ensure_empty_plate_reference(session, clip.episode.project, scene, settings=settings)
    profile = ensure_empty_fl2va_profile(session, clip.episode.project)
    return profile, plate_ref


def _compile_spec(clip_spec_json: dict) -> dict:
    return json.loads(json.dumps(clip_spec_json))


def spatial_sides(spec: dict) -> dict[str, str]:
    """ClipSpec spatial_blocking (selected by subject_index) -> screen side per speaker_key."""
    keys = {b.get("subject_index"): b.get("speaker_key") for b in spec.get("bindings") or []}
    sides = {}
    for item in spec.get("spatial_blocking") or []:
        zone = str(item.get("horizontal_zone") or "").upper()
        side = next((s for s in ("left", "right", "center") if s.upper() in zone), None)
        if side and keys.get(item.get("subject_index")):
            sides[keys[item["subject_index"]]] = side
    return sides


def compile_checked(spec: dict, inputs: dict) -> dict:
    compiled = compile_v31(spec, inputs)
    if compiled["split_required"]:
        raise V31Error("SPLIT_REQUIRED", "; ".join(compiled["split_reasons"]))
    failures = check_v31(spec, compiled)
    if failures:
        raise V31Error("V31_COVERAGE_FAILED", ", ".join(failures))
    return compiled


def apply_v31(session: Session, request: Any, *, overrides: dict | None = None, scene_override: str | None = None) -> Any:
    """Return a new CandidateGenerationRequest whose prompt, bindings, references and length come from r5-v3.1."""
    clip = session.get(Clip, request.clip_id)
    profile = session.get(WorkflowProfile, request.workflow_profile_id)
    role = request.workflow_role
    continues = role in (WorkflowRole.CONTINUE, WorkflowRole.SPEAKER_FIX) or (role is None and profile.mode is WorkflowMode.CONTINUE)
    spec = _compile_spec(request.clip_spec_json)
    spec.update({k: v for k, v in (overrides or {}).items() if k in OVERRIDE_FIELDS and v is not None})
    old = tuple(request.references)
    if not spec.get("dialogue_turns") and not spec.get("intentional_vocal_events") and any(getattr(r, "role", None) == "EMPTY_PLATE" for r in old):
        spec["present_subject_keys"] = []
    inputs, characters, voices = build_inputs(session, clip, spec, mode="CONTINUE" if continues else "START",
                                              context_frames=request.video_context or 22, scene_override=scene_override)
    inputs["spatial_sides"] = spatial_sides(spec)
    plan = session.get(ClipTurnPlan, clip.id)
    if not continues and plan is not None and plan.segment_index > 1 and plan.reason == "turn_split" and plan.speaker_key:
        inputs["cut_to"] = plan.speaker_key
    compiled = compile_checked(spec, inputs)

    # references: empty_plate takes only the scene plate image; otherwise keep preset rows renumbered to compiled order
    new_refs = []
    if compiled.get("empty_plate"):
        plate = session.get(Reference, uuid.UUID(inputs["empty_plate"]["reference_id"]))
        new_refs.append(ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path=plate.managed_path,
            reference_id=str(plate.id), reference_version=plate.version, checksum=plate.checksum, role="EMPTY_PLATE"))
    else:
        if any(r.slot_kind not in (ReferenceSlotKind.PICTURE, ReferenceSlotKind.AUDIO) for r in old):
            raise V31Error("UNSUPPORTED_REFERENCE_KIND", "r5-v3.1 handles picture and voice references only")
        for b in compiled["bindings"]:
            char = characters[b["speaker_key"]]
            picture = session.get(Reference, char.picture_reference_id)
            if picture is None:
                raise V31Error("PICTURE_REFERENCE_MISSING", char.display_name)
            template = next((r for r in old if r.slot_kind is ReferenceSlotKind.PICTURE and r.reference_id == str(picture.id)), None) \
                or next((r for r in old if r.slot_kind is ReferenceSlotKind.PICTURE
                         and (r.speaker_key == b["speaker_key"] or (r.subject_key or "").casefold() == char.character_id.casefold())), None)
            if template is not None:
                new_refs.append(template.model_copy(update={
                    "slot_index": b["picture_slot"], "reference_id": str(picture.id), "reference_version": picture.version,
                    "checksum": picture.checksum, "input_path": picture.managed_path}))
            else:
                new_refs.append(ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=b["picture_slot"], input_path=picture.managed_path,
                    reference_id=str(picture.id), reference_version=picture.version, checksum=picture.checksum,
                    role="CHARACTER_IDENTITY", subject_key=char.character_id, speaker_key=char.speaker_key))
        if compiled.get("environment"):
            picture = session.get(Reference, uuid.UUID(inputs["scene_picture"]["reference_id"]))
            new_refs.append(ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=compiled["environment"]["picture_slot"], input_path=picture.managed_path,
                reference_id=str(picture.id), reference_version=picture.version, checksum=picture.checksum, role="SCENE"))
        for b in sorted((b for b in compiled["bindings"] if b["audio"]), key=lambda item: item["audio"]):
            voice = voices[b["speaker_key"]]
            template = next((r for r in old if r.slot_kind is ReferenceSlotKind.AUDIO and r.speaker_key == b["speaker_key"]), None)
            if template is not None:
                new_refs.append(template.model_copy(update={
                    "slot_index": b["audio"], "reference_id": str(voice.id), "reference_version": voice.version,
                    "checksum": voice.checksum, "input_path": voice.managed_path, "is_primary_voice": True}))
            else:
                new_refs.append(ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO, slot_index=b["audio"], input_path=voice.managed_path,
                    reference_id=str(voice.id), reference_version=voice.version, checksum=voice.checksum,
                    role="VOICE", speaker_key=b["speaker_key"], is_primary_voice=True))

    # ClipSpec bindings follow the compiled numbering so the reference / voice authority checks prove the same mapping
    bound = {b["speaker_key"]: b for b in compiled["bindings"]}
    spare = len(bound)
    bindings = []
    for binding in spec.get("bindings") or []:
        b = bound.get(binding["speaker_key"])
        item = dict(binding)
        if b:
            item["subject_index"], item["picture_slot_indexes"] = b["subject"], [b["picture_slot"]]
        else:
            spare += 1
            item["subject_index"], item["picture_slot_indexes"] = spare, []
        item["audio_slot_index"] = (b["audio"] if b and b["audio"] else item["subject_index"] + 10)
        bindings.append(item)
    spec["bindings"] = bindings

    prompt = compiled["prompt"]
    tags = {k: f"<Audio {b['audio']}>" for k, b in bound.items() if b["sx"]}
    turns = spec.get("dialogue_turns") or []
    result = H3ExecutionPromptResult(
        version=compiled["compiler_version"], prompt_profile=compiled["compiler_version"], text=prompt, sha256=_sha(prompt),
        mode="SPEECH" if turns else "SILENT", active_speakers=tuple(tags), active_audio_slots=tuple(bound[k]["audio"] for k in tags),
        dialogue_occurrences={str(t.get("order")): 1 for t in turns},
        dialogue_sha256=str(request.quality_gate_json.get("dialogue_sha256") or _sha("\n".join(t["text"] for t in turns))),
    )
    summary = {k: v for k, v in compiled.items() if k != "prompt"}
    quality = dict(request.quality_gate_json)
    quality.update({
        "prompt_profile": compiled["compiler_version"], "prompt_sha256": result.sha256, "h3_execution_prompt_sha256": result.sha256,
        "h3_execution_prompt": result.model_dump(mode="json"), "speaker_audio_tags": tags, "v3_frozen_composition": None,
        "v31": summary, "v31_inputs": inputs,
        "h3_prompt_semantic_coverage": {"profile": compiled["compiler_version"], "violations": []},
        "h3_prompt_contract_audit": {"profile": compiled["compiler_version"], "checked_at_submission": True},
        "h3_prompt_provenance": {"h3_prompt_mode": result.mode, "official_prompt_spec_version": compiled["compiler_version"]},
    })
    audio_contract = dict(quality.get("audio_contract") or {})
    audio_contract.update({"active_audio_slot_indexes": sorted(bound[k]["audio"] for k in tags),
                           "primary_voice_slots": {k: bound[k]["audio"] for k in tags}})
    quality["audio_contract"] = audio_contract
    contract = dict(request.production_contract_json or {})
    contract["speaker_voice_authority"] = {"valid": True, "bindings": tags}
    clip_spec_json = dict(request.clip_spec_json)
    clip_spec_json.update({"bindings": bindings, **{k: spec[k] for k in OVERRIDE_FIELDS if spec.get(k) is not None}})
    if compiled.get("cut_to"):  # only the speaker is in this shot; the reference authority checks follow the shot
        clip_spec_json["present_subject_keys"] = [compiled["cut_to"]]
    return replace(request, prompt=prompt, references=tuple(new_refs), quality_gate_json=quality,
                   production_contract_json=contract, clip_spec_json=clip_spec_json)


def uses_v31(session: Session, clip_id: uuid.UUID) -> bool:
    clip = session.get(Clip, clip_id)
    if clip is None:
        return False
    return _active_revision(session, clip.id) is not None or episode_compiler(session, clip.episode_id) == "v3"


def link_planned(session: Session, clip_id: uuid.UUID) -> bool:
    """Switch-on only: a hand-planned Clip directly after the Episode's last canonical Clip gets the explicit link that
    the resume point requires (the automatic planner writes it when it creates a Clip; the planned-Clip API does not)."""
    clip = session.get(Clip, clip_id)
    if clip is None or clip.status is not ClipStatus.PLANNED or clip.previous_canonical_clip_id or not uses_v31(session, clip_id):
        return False
    last_id = clip.episode.last_canonical_clip_id
    last = session.get(Clip, last_id) if last_id else None
    if last is None or last.clip_index != clip.clip_index - 1:
        return False
    clip.previous_canonical_clip_id = last.id
    return True


def promote_planned(session: Session, clip_id: uuid.UUID) -> None:
    """Switch-on only: a hand-planned Clip may enter PROMPT_READY (a legal state-machine step) once its prompt compiled."""
    clip = session.get(Clip, clip_id)
    if clip is not None and clip.status is ClipStatus.PLANNED and uses_v31(session, clip_id):
        assert_clip_transition(clip.status, ClipStatus.PROMPT_READY)
        clip.status = ClipStatus.PROMPT_READY
        session.flush()


def maybe_apply_v31(session: Session, request: Any) -> Any:
    """Switch off and no recompiled revision -> the very same object (legacy behaviour)."""
    clip = session.get(Clip, request.clip_id)
    if clip is None:
        return request
    revision = _active_revision(session, clip.id)
    if revision is None and episode_compiler(session, clip.episode_id) != "v3":
        return request
    return apply_revision(session, request, revision) if revision else apply_v31(session, request)


def apply_revision(session: Session, request: Any, revision: ClipPromptRevision) -> Any:
    applied = apply_v31(session, request, overrides=dict(revision.overrides_json or {}), scene_override=revision.scene_id)
    quality = dict(applied.quality_gate_json)
    quality["v31_revision"] = {"id": str(revision.id), "revision": revision.revision}
    return replace(applied, quality_gate_json=quality)


def needs_rebase(session: Session, parent: Candidate) -> ClipPromptRevision | None:
    """A reroll uses a recompiled revision that is newer than what the parent Candidate was built from."""
    revision = _active_revision(session, parent.clip_id)
    if revision is None:
        return None
    used = ((parent.qc_review_json or {}).get("v31_revision") or {}).get("revision")
    return revision if used != revision.revision else None


def stage(session: Session, request: Any) -> Any:
    from h3_studio.production.reference_staging import stage_reference_injections

    settings = get_settings()
    staged = stage_reference_injections(session, request.references, project_root=settings.resolved_project_root,
                                        input_root=settings.comfyui_input_root)
    return replace(request, references=staged.references,
                   reference_staging_json={"required": len(staged.records), "staged": len(staged.records),
                                           "ready": staged.ready, "references": list(staged.records)})


def expand_v3_references(
    session: Session,
    project_id: uuid.UUID,
    base_references: tuple[ReferenceInjection, ...],
) -> tuple[tuple[ReferenceInjection, ...], bool]:
    """Append registry characters (picture + active voice) missing from the locked 2-cast preset."""
    characters = list(
        session.scalars(
            select(PromptCharacter)
            .where(PromptCharacter.project_id == project_id)
            .order_by(PromptCharacter.speaker_key)
        )
    )
    if not characters:
        return base_references, False
    refs = list(base_references)
    used_pic = {r.slot_index for r in refs if r.slot_kind is ReferenceSlotKind.PICTURE}
    used_aud = {r.slot_index for r in refs if r.slot_kind is ReferenceSlotKind.AUDIO}
    have_pic = {r.speaker_key for r in refs if r.slot_kind is ReferenceSlotKind.PICTURE and r.speaker_key}
    have_aud = {r.speaker_key for r in refs if r.slot_kind is ReferenceSlotKind.AUDIO and r.speaker_key}
    expanded = False
    for char in characters:
        preferred = int(char.speaker_key[1:]) if char.speaker_key.startswith("s") and char.speaker_key[1:].isdigit() else None
        if char.speaker_key not in have_pic and char.picture_reference_id is not None:
            pic = session.get(Reference, char.picture_reference_id)
            if pic is not None and (pic.managed_path or pic.source_uri):
                slot = preferred if preferred and preferred not in used_pic else (max(used_pic, default=0) + 1)
                used_pic.add(slot)
                refs.append(ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=slot,
                    input_path=str(pic.managed_path or pic.source_uri),
                    reference_id=str(pic.id), reference_version=pic.version, checksum=pic.checksum,
                    role="CHARACTER_IDENTITY", subject_key=char.character_id,
                    entity_key=char.character_id, speaker_key=char.speaker_key,
                ))
                have_pic.add(char.speaker_key)
                expanded = True
        if char.speaker_key not in have_aud:
            profile = session.scalar(
                select(VoiceProfile).where(
                    VoiceProfile.project_id == project_id,
                    VoiceProfile.character_id == char.character_id,
                    VoiceProfile.active.is_(True),
                )
            )
            aud_id = (profile.generation_reference_id if profile else None) or char.derived_audio_reference_id or char.original_audio_reference_id
            aud = session.get(Reference, aud_id) if aud_id is not None else None
            if aud is not None and (aud.managed_path or aud.source_uri):
                slot = preferred if preferred and preferred not in used_aud else (max(used_aud, default=0) + 1)
                used_aud.add(slot)
                refs.append(ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO, slot_index=slot,
                    input_path=str(aud.managed_path or aud.source_uri),
                    reference_id=str(aud.id), reference_version=aud.version, checksum=aud.checksum,
                    role="VOICE", subject_key=char.character_id,
                    entity_key=char.character_id, speaker_key=char.speaker_key, is_primary_voice=True,
                ))
                have_aud.add(char.speaker_key)
                expanded = True
    return tuple(refs), expanded


def validate_v3_registry_speaker_graph(
    session: Session,
    *,
    project_id: uuid.UUID,
    spec: Any,
    references: tuple[ReferenceInjection, ...],
) -> None:
    """Validate ClipSpec speakers and present subjects against PromptCharacter + resolved v3 references."""
    chars = {
        c.speaker_key: c
        for c in session.scalars(select(PromptCharacter).where(PromptCharacter.project_id == project_id))
    }
    pic_speakers = {r.speaker_key for r in references if r.slot_kind is ReferenceSlotKind.PICTURE and r.speaker_key}
    aud_speakers = {r.speaker_key for r in references if r.slot_kind is ReferenceSlotKind.AUDIO and r.speaker_key}
    for key in (spec.present_subject_keys or ()):
        if key not in chars or key not in pic_speakers:
            raise V31Error("ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY", f"{key} missing from v3 character picture references")
    for turn in (spec.dialogue_turns or ()):
        if turn.speaker_key not in chars or turn.speaker_key not in aud_speakers:
            raise V31Error("VOICE_REFERENCE_MISSING", f"{turn.speaker_key} missing from v3 voice references")


def apply_v3_scene_packet_authority(session: Session, clip: Clip, spec: dict, story_packet: Any) -> Any:
    """Sync current_temporal_authority / transition when a v3 Clip explicitly selects a PromptScene or shot_plan=cut."""
    if not uses_v31(session, clip.id):
        return story_packet
    setting = session.get(EpisodePromptSetting, clip.episode_id)
    scene_key = spec.get("scene_id") or (setting.default_scene_id if setting else None)
    scene = (
        session.scalar(select(PromptScene).where(PromptScene.project_id == clip.episode.project_id, PromptScene.scene_id == scene_key))
        if scene_key else None
    )
    updates: dict[str, Any] = {}
    changed = False
    if scene is not None:
        cur_temp = dict(story_packet.current_temporal_authority or {})
        if scene.time_of_day and scene.time_of_day != cur_temp.get("time_of_day"):
            cur_temp["time_of_day"] = scene.time_of_day
            changed = True
        if scene.lighting and scene.lighting != cur_temp.get("lighting_phase"):
            cur_temp["lighting_phase"] = scene.lighting
            changed = True
        if scene.location and scene.location != cur_temp.get("location"):
            cur_temp["location"] = scene.location
            changed = True
        if changed:
            updates["current_temporal_authority"] = cur_temp
            env = dict(story_packet.clip_planning_envelope or {})
            env["current_temporal_state"] = cur_temp
            updates["clip_planning_envelope"] = env
    is_new_scene_cut = (
        clip.clip_index > 1
        and getattr(story_packet, "scene_transition_authority", None) == SceneTransitionMode.NEW_SCENE_REESTABLISH
    )
    if is_new_scene_cut:
        env = dict(updates.get("clip_planning_envelope") or story_packet.clip_planning_envelope or {})
        env["temporal_transition_authorized"] = True
        updates["clip_planning_envelope"] = env
        updates["previous_actual_ending_state"] = {}
    # Allow intentional cross-speaker echo/overlapping exclamation (e.g. "LUCA & ALBERTO: WHAT?!") in v3 scripts
    cur_turns = [t for t in (spec.get("dialogue_turns") or ()) if isinstance(t, dict) and str(t.get("text") or "").strip()]
    if cur_turns and getattr(story_packet, "recent_accepted_clips", None):
        cur_pairs = {(" ".join(str(t.get("text") or "").casefold().split()), t.get("speaker_key")) for t in cur_turns}
        prev_pairs = {
            (" ".join(str(pt.get("text") or "").casefold().split()), pt.get("speaker_key"))
            for prev in story_packet.recent_accepted_clips
            for pt in ((prev.get("clip_spec") or {}).get("dialogue_turns") or ())
            if isinstance(pt, dict) and str(pt.get("text") or "").strip()
        }
        overlap_texts = {tx for tx, _ in cur_pairs} & {tx for tx, _ in prev_pairs}
        if overlap_texts and not (cur_pairs & prev_pairs):
            env = dict(updates.get("clip_planning_envelope") or story_packet.clip_planning_envelope or {})
            env["authored_callback_allowed"] = True
            updates["clip_planning_envelope"] = env
    if updates:
        return story_packet.model_copy(update=updates)
    return story_packet


def recompile_sha(spec: dict, quality: dict) -> tuple[str, list[str], dict]:
    """Server-side recompile for the submission contract."""
    compiled = compile_v31(spec, quality["v31_inputs"])
    return _sha(compiled["prompt"].strip()), check_v31(spec, compiled), compiled
