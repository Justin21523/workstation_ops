"""Structured script-to-H3 ingestion service & auto-scene registration (draft).

Turns a raw freeform or dirty screenplay into:
1. Auto-registered PromptScene rows in prompt_scenes (marked draft in source_note when newly extracted).
2. Persistent Act / Scene / Beat / PLANNED Clip rows inside the target Episode.
3. Deterministically sanitized ClipSpecs (no stage directions / vocal cues / Narrator inside dialogue).
4. r5-v3.4 expanded single-speaker turn segments with same-scene 5/5 and cross-scene START transitions,
   plus compiled r5-v3.4 prompt/contract dry-run audit (zero ComfyUI video renders).
"""

from __future__ import annotations

import copy
import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Clip,
    ClipTurnPlan,
    Episode,
    EpisodePromptSetting,
    PromptCharacter,
    PromptScene,
    Scene,
)
from h3_studio.domain.enums import ClipStatus, SceneTransitionMode
from h3_studio.planning.dirty_script_sanitizer import (
    is_narrator_speaker,
    resolve_speaker_keys,
    sanitize_clip_payload,
    strip_negations_for_positive_prose,
)
from h3_studio.planning.h3_prompt_v3.apply import build_inputs, compile_checked
from h3_studio.planning.h3_prompt_v3.turns import expand_spec
from h3_studio.planning.schemas import (
    ClipSpec,
    SpeakerBinding,
)
from h3_studio.planning.service import PlanningService

SCRIPT_INGESTION_SYSTEM_PROMPT = """You are the H3 Production Studio script structuring and cinematic director planner.
Convert the supplied screenplay into structured scenes and sequential story clips as ONE strict JSON object.
Rules:
1. Extract every distinct location/scene in order. Use a concise lowercase snake_case scene_id (e.g. "rocky_cove_sunset", "martas_farmhouse_kitchen").
2. Keep scene descriptions (location, time_of_day, lighting, landmarks, ambience) concrete, visual, positive English (no negative words like no, not, never, without).
3. Map speaking characters ONLY to valid speaker_key values from the supplied character roster.
4. CRITICAL: Preserve EVERY character's spoken dialogue lines verbatim inside clips[*].dialogue_turns (including foreign phrases like "Silenzio, Bruno!" and full multi-sentence monologues). Never omit, drop, or summarize spoken dialogue into actions/summary, and never emit an empty dialogue_turns array for clips where characters speak.
5. NEVER place Narrator / third-person description inside dialogue_turns; put narrator prose in narration_notes only.
6. Remove stage directions like (whispers nervously, looking over his shoulder) and nonverbal cues like *laughs* or *sighs* from dialogue_turns[].text; route acting/physical behavior into actions and vocal cues into intentional_vocal_events (e.g. "Alberto laughs", "Alberto sighs").
7. Keep every clip inside a single scene_id (cross-scene transitions start a new clip). Break EVERY dialogue scene into multiple shot clips in clips[*] (1-2 dialogue turns per clip; NEVER dump an entire scene's dialogue into one clip) and populate dialogue_turns faithfully.
8. CINEMATIC DIRECTION (MANDATORY): Design rich, varied film grammar per clip matching dramatic tension, physical blocking, and emotion. You MUST use at least 4 different shot_size values and at least 4 different camera_movement values across clips[*]. FORBIDDEN to keep one framing/movement across all turns of a scene!
   - Vary shot_size across: "wide" (establishing/scale), "medium_wide", "medium", "medium_close_up" (emotional emphasis), "close_up" (intense reaction/confession), "over_the_shoulder" (tense two-character confrontation).
   - Vary camera_angle across: "eye_level", "low_angle" (dominant/heroic), "high_angle" (vulnerable/observational), "over_the_shoulder".
   - Vary camera_movement across: "push_in" (building tension/intimacy), "pull_out" (reveal/release/exit), "pan_left", "pan_right", "tilt_up", "tilt_down", "orbit_left", "orbit_right" (dynamic 3D circling), "tracking" (walking/movement), "gentle_handheld" (raw immediacy), "static" (only deliberate calm pause).
   - Match prose in clips[*].camera to shot_size + camera_angle + camera_movement in clean MiniMax base-en phrasing, and put vivid blocking/gestures in actions.
   - Set transition_style on scene-opening/cross-scene clips: "fade_black" (location or time jump, default), "dissolve" (emotional/reflective transition), or "hard_cut" (sudden shock/contrast)."""


class ExtractedSceneSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scene_id: str
    title: str
    location: str
    time_of_day: str = ""
    lighting: str = ""
    landmarks: str = ""
    ambience: str = "Gentle natural environmental ambience."
    participants: tuple[str, ...]


class ExtractedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_key: str
    text: str
    delivery_intent: str | None = None
    performance_intent: str = ""


class ExtractedScriptClip(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scene_id: str
    purpose: str
    story_intent: str
    camera: str = "Medium wide shot, the camera pushes in smoothly at slow speed."
    shot_size: Literal[
        "wide", "medium_wide", "medium", "medium_close_up", "close_up", "over_the_shoulder"
    ] = "medium"
    camera_angle: Literal[
        "eye_level", "low_angle", "high_angle", "over_the_shoulder"
    ] = "eye_level"
    camera_movement: Literal[
        "static", "push_in", "pull_out", "pan_left", "pan_right",
        "tilt_up", "tilt_down", "orbit_left", "orbit_right", "tracking", "gentle_handheld",
    ] = "push_in"
    transition_style: Literal["hard_cut", "fade_black", "dissolve"] = "fade_black"
    actions: str
    audio: str = "Subtle natural ambience."
    continuity: str = "Preserve character positioning and lighting."
    ending_state: str = "Characters hold their closing pose calmly."
    present_subject_keys: tuple[str, ...]
    dialogue_turns: tuple[ExtractedTurn, ...]
    intentional_vocal_events: tuple[str, ...]
    narration_notes: tuple[str, ...]


class ScriptIngestionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_title: str
    summary: str = ""
    scenes: tuple[ExtractedSceneSpec, ...]
    clips: tuple[ExtractedScriptClip, ...]


def _slugify_scene_id(raw: str, fallback_idx: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    return (slug[:72] if slug else f"scene_{fallback_idx}")


def _scene_default_blocking(
    participant_keys: list[str],
) -> dict[str, str]:
    slots = ("left", "right", "center")
    return {sk: slots[min(idx, len(slots) - 1)] for idx, sk in enumerate(participant_keys[:3])}


def _ensure_draft_prompt_scenes(
    session: Session,
    *,
    project_id: uuid.UUID,
    episode_id: uuid.UUID,
    extracted_scenes: tuple[ExtractedSceneSpec, ...],
    characters: list[dict[str, Any]],
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Ensure every extracted scene exists in prompt_scenes; new ones are tagged 'draft'."""
    slug_map: dict[str, str] = {}
    registered: list[dict[str, Any]] = []

    for idx, scene in enumerate(extracted_scenes, 1):
        sid = _slugify_scene_id(scene.scene_id or scene.title, idx)
        slug_map[scene.scene_id] = sid
        row = session.get(PromptScene, (project_id, sid))
        part_keys: list[str] = []
        for raw_p in scene.participants:
            for k in resolve_speaker_keys(raw_p, characters):
                if k not in part_keys:
                    part_keys.append(k)
        if not part_keys:
            part_keys = [c["speaker_key"] for c in characters]

        if row is None:
            row = PromptScene(
                project_id=project_id,
                scene_id=sid,
                location=strip_negations_for_positive_prose(scene.location) or scene.title,
                time_of_day=strip_negations_for_positive_prose(scene.time_of_day).rstrip("."),
                lighting=strip_negations_for_positive_prose(scene.lighting) or "Warm balanced natural light.",
                landmarks=strip_negations_for_positive_prose(scene.landmarks),
                ambience=strip_negations_for_positive_prose(scene.ambience) or "Gentle natural ambience.",
                people_policy="cast_only",
                default_blocking_json=_scene_default_blocking(part_keys),
                source_note=f"draft: auto-extracted from script (episode {episode_id})",
            )
            session.add(row)
            scene_status = "draft"
        else:
            scene_status = "draft" if (row.source_note or "").strip().lower().startswith("draft") else "existing"

        registered.append(
            {
                "scene_id": row.scene_id,
                "status": scene_status,
                "location": row.location,
                "time_of_day": row.time_of_day,
                "lighting": row.lighting,
                "landmarks": row.landmarks,
                "ambience": row.ambience,
                "people_policy": row.people_policy,
                "default_blocking": dict(row.default_blocking_json or {}),
                "source_note": row.source_note,
            }
        )
    session.flush()
    return slug_map, registered


def _build_clip_bindings(
    present_keys: list[str],
    characters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_key = {c["speaker_key"]: c for c in characters}
    bindings: list[dict[str, Any]] = []
    for idx, sk in enumerate(present_keys, 1):
        c = by_key[sk]
        bindings.append(
            SpeakerBinding(
                entity_key=c["character_id"],
                subject_key=c["character_id"],
                character_label=c["name"],
                speaker_key=sk,
                subject_index=idx,
                picture_slot_indexes=(idx,),
                audio_slot_index=idx,
            ).model_dump(mode="json")
        )
    return bindings


def _validate_flat_prompt(prompt: str, turns: list[dict[str, Any]], filtered_narrator: list[str]) -> list[str]:
    issues: list[str] = []
    if not prompt or "<Subject " not in prompt:
        issues.append("missing <Subject k> binding in compiled prompt")
    spoken = re.findall(r"<d>\[\w+\]\s*(.*?)</d>", prompt)
    if turns and len(spoken) != len(turns):
        issues.append(f"dialogue segment count mismatch: prompt={len(spoken)} vs spec={len(turns)}")
    for s in spoken:
        if re.search(r"\([^)]+\)|\*[^*]+\*", s):
            issues.append(f"unstripped stage direction/cue inside <d>: {s!r}")
    for nline in filtered_narrator:
        probe = nline.strip()
        if len(probe) >= 12 and any(probe.casefold() in s.casefold() for s in spoken):
            issues.append(f"narrator prose leaked into spoken <d>: {probe!r}")
    return issues


async def ingest_script_for_episode(
    session: Session,
    episode: Episode,
    service: PlanningService,
    *,
    raw_script: str,
    creative_direction: str = "",
    auto_expand_turns: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Parse raw screenplay via LLM planner, auto-register draft PromptScenes, sanitize, and r5-v3.4 compile."""
    prompt_chars = list(
        session.scalars(
            select(PromptCharacter)
            .where(PromptCharacter.project_id == episode.project_id)
            .order_by(PromptCharacter.speaker_key)
        )
    )
    characters = [
        {
            "speaker_key": c.speaker_key,
            "character_id": c.character_id,
            "name": c.display_name,
            "display_name": c.display_name,
            "identity_marker": c.identity_marker,
        }
        for c in prompt_chars
    ]
    context = {
        "episode_id": str(episode.id),
        "episode_title": episode.title,
        "characters": characters,
        "creative_direction": creative_direction,
        "raw_script": raw_script,
    }
    plan_dict = await service.propose_structured(
        ScriptIngestionPlan,
        context,
        instruction=SCRIPT_INGESTION_SYSTEM_PROMPT,
        max_tokens=8192,
    )
    plan = ScriptIngestionPlan.model_validate(plan_dict)
    if not plan.scenes or not plan.clips:
        raise ValueError("ScriptIngestionPlan requires at least one scene and one clip")

    # Ensure Episode has v3 prompt compiler enabled
    ep_setting = session.get(EpisodePromptSetting, episode.id)
    slug_map, registered_scenes = _ensure_draft_prompt_scenes(
        session,
        project_id=episode.project_id,
        episode_id=episode.id,
        extracted_scenes=plan.scenes,
        characters=characters,
    )
    first_scene_slug = slug_map[plan.scenes[0].scene_id]
    if ep_setting is None:
        ep_setting = EpisodePromptSetting(
            episode_id=episode.id,
            prompt_compiler="v3",
            default_scene_id=first_scene_slug,
            options_json={},
        )
        session.add(ep_setting)
    else:
        ep_setting.prompt_compiler = "v3"
        if not ep_setting.default_scene_id:
            ep_setting.default_scene_id = first_scene_slug

    # Persist Act -> Scenes -> Beats so StoryPosition / StoryPacket invariants stay satisfied
    act_seq = max((a.sequence_number for a in episode.acts), default=0) + 1
    act = Act(
        episode=episode,
        sequence_number=act_seq,
        title=plan.episode_title,
        purpose=plan.summary or "Script ingestion act",
        entry_state_json={"scene_id": first_scene_slug},
        exit_state_json={"completed": True},
    )
    session.add(act)
    session.flush()

    scene_rows_by_slug: dict[str, Scene] = {}
    beat_rows_by_slug: dict[str, Beat] = {}
    for seq_idx, sc in enumerate(plan.scenes, 1):
        slug = slug_map[sc.scene_id]
        sc_row = Scene(
            act=act,
            sequence_number=seq_idx,
            title=sc.title,
            location=sc.location,
            purpose=f"Scene: {sc.title}",
            entry_state_json={"scene_id": slug},
            required_exit_state_json={"scene_id": slug, "done": True},
        )
        session.add(sc_row)
        session.flush()
        beat_row = Beat(
            scene=sc_row,
            sequence_number=1,
            title=f"{sc.title} Beat",
            objective=f"Execute {sc.title}",
        )
        session.add(beat_row)
        session.flush()
        scene_rows_by_slug[slug] = sc_row
        beat_rows_by_slug[slug] = beat_row

    # Build sanitized ClipSpecs and expand via r5-v3.4 turns + continuity rules
    next_idx = max((c.clip_index for c in episode.clips), default=0) + 1
    output_clips: list[dict[str, Any]] = []
    schema_errors: list[str] = []
    compiler_errors: list[str] = []
    flat_key_issues: list[str] = []
    total_narrator_filtered: list[str] = []
    total_vocals: list[str] = []
    total_perf_cues: list[str] = []
    cleaned_turn_total = 0

    prev_scene_slug: str | None = None
    prev_speaker_key: str | None = None
    seen_scene_action_sentences: dict[str, set[str]] = {}
    clips_per_beat: dict[uuid.UUID, int] = {}

    for raw_clip in plan.clips:
        slug = slug_map.get(raw_clip.scene_id) or first_scene_slug
        sc_row = scene_rows_by_slug[slug]
        beat_row = beat_rows_by_slug[slug]

        raw_dict = raw_clip.model_dump(mode="json")
        # Also filter explicit narration_notes where narrator lines were placed
        clip_narrator = [n.strip() for n in (raw_clip.narration_notes or ()) if n.strip()]
        sanitized, audit = sanitize_clip_payload(raw_dict, characters)
        clip_narrator.extend(audit["dropped_narrator_turns"])
        # Filter if any narration note accidentally matched a dialogue line (rare LLM echo)
        filtered_turns = []
        for t in sanitized["dialogue_turns"]:
            if is_narrator_speaker(t["speaker_key"]):
                clip_narrator.append(t["text"])
                continue
            filtered_turns.append(t)
        sanitized["dialogue_turns"] = filtered_turns
        cleaned_turn_total += len(filtered_turns)
        total_narrator_filtered.extend(clip_narrator)
        total_vocals.extend(audit["routed_vocal_events"])
        total_perf_cues.extend(audit["routed_performance_cues"])

        # Deduplicate repeated one-shot trigger actions across clips within the same scene
        seen_actions = seen_scene_action_sentences.setdefault(slug, set())
        raw_act_sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", sanitized["actions"]) if s.strip()]
        fresh_sents = [s for s in raw_act_sents if s.casefold() not in seen_actions]
        for s in fresh_sents:
            seen_actions.add(s.casefold())
        if fresh_sents:
            sanitized["actions"] = " ".join(fresh_sents)
        elif raw_act_sents:
            names = " and ".join(
                c["name"] for c in characters if c["speaker_key"] in sanitized["present_subject_keys"]
            ) or "Characters"
            sanitized["actions"] = f"{names} remain engaged in the same setting, holding natural continuity."

        bindings = _build_clip_bindings(sanitized["present_subject_keys"], characters)
        shot_size_val = raw_clip.shot_size
        angle_val = raw_clip.camera_angle
        move_val = raw_clip.camera_movement
        transition_val = raw_clip.transition_style
        cam_text = str(sanitized["camera"] or "").strip()
        cam_lower = cam_text.lower()
        cam_parts = []
        if shot_size_val and shot_size_val.replace("_", " ") not in cam_lower and shot_size_val.replace("_", "-") not in cam_lower:
            cam_parts.append(shot_size_val.replace("_", " "))
        if angle_val and angle_val != "eye_level" and angle_val.replace("_", " ") not in cam_lower and angle_val.replace("_", "-") not in cam_lower:
            cam_parts.append(angle_val.replace("_", " "))
        if move_val and move_val.replace("_", " ") not in cam_lower and move_val.replace("_", "-") not in cam_lower:
            cam_parts.append(move_val.replace("_", " "))
        enriched_camera = f"{cam_text.rstrip('.')} ({', '.join(cam_parts)})." if (cam_parts and cam_text) else (cam_text or ", ".join(cam_parts) or "Medium shot, static framing.")

        base_spec_payload = {
            "purpose": sanitized["purpose"],
            "story_intent": sanitized["story_intent"],
            "style": sanitized["style"],
            "continuity": sanitized["continuity"],
            "camera": enriched_camera,
            "shot_size": shot_size_val,
            "camera_angle": angle_val,
            "camera_movement": move_val,
            "transition_style": transition_val,
            "actions": sanitized["actions"],
            "audio": sanitized["audio"],
            "ending_state": sanitized["ending_state"],
            "bindings": bindings,
            "present_subject_keys": sanitized["present_subject_keys"],
            "dialogue_turns": sanitized["dialogue_turns"],
            "intentional_vocal_events": sanitized["intentional_vocal_events"],
            "first_speaker": sanitized["first_speaker"],
            "last_speaker": sanitized["last_speaker"],
            "scene_id": slug,
        }
        try:
            validated_spec = ClipSpec.model_validate(base_spec_payload).model_dump(mode="json")
        except Exception as exc:
            schema_errors.append(f"base clip schema invalid ({slug}): {exc}")
            continue

        if auto_expand_turns and (validated_spec.get("dialogue_turns") or validated_spec.get("intentional_vocal_events")):
            segments = expand_spec(
                validated_spec,
                characters,
                switch_mode="auto",
                context_frames=5,
                max_total_frames=141,
            )
        else:
            segments = [{
                "spec": copy.deepcopy(validated_spec),
                "role": "START",
                "speaker_key": validated_spec.get("first_speaker"),
                "estimated_frames": 107,
                "reason": "single",
            }]

        _seg_prog = (
            ("medium", "eye_level", "push_in"),
            ("medium_close_up", "over_the_shoulder", "orbit_left"),
            ("over_the_shoulder", "eye_level", "pan_right"),
            ("medium_wide", "low_angle", "pull_out"),
            ("close_up", "eye_level", "gentle_handheld"),
            ("medium", "eye_level", "tilt_up"),
        )
        for seg_i, seg in enumerate(segments):
            seg_spec = copy.deepcopy(seg["spec"])
            if len(segments) > 1 and seg_i >= 1:
                sz, ag, mv = _seg_prog[seg_i % len(_seg_prog)]
                seg_spec["shot_size"] = sz
                seg_spec["camera_angle"] = ag
                seg_spec["camera_movement"] = mv
                seg_spec["camera"] = f"{sz.replace('_', ' ').title()}, {ag.replace('_', ' ')}, camera {mv.replace('_', ' ')}."
            try:
                seg_spec_valid = ClipSpec.model_validate(seg_spec).model_dump(mode="json")
            except Exception as exc:
                schema_errors.append(f"segment clip schema invalid ({slug}): {exc}")
                continue

            is_scene_change = prev_scene_slug is None or slug != prev_scene_slug
            if is_scene_change:
                role = "START"
                context_frames = 0
                transition_mode = SceneTransitionMode.NEW_SCENE_REESTABLISH.value
            else:
                # Same-scene continuity: always 5/5 (SPEAKER_FIX, context_frames=5)
                role = "SPEAKER_FIX"
                context_frames = 5
                transition_mode = SceneTransitionMode.SAME_SCENE_CONTINUATION.value

            clip_row = Clip(
                episode_id=episode.id,
                clip_index=next_idx,
                act_id=act.id,
                scene_id=sc_row.id,
                beat_id=beat_row.id,
                status=ClipStatus.PLANNED,
                purpose=seg_spec_valid["purpose"],
                expected_first_speaker=seg_spec_valid.get("first_speaker"),
                expected_last_speaker=seg_spec_valid.get("last_speaker"),
                planning_snapshot_json={
                    "scene_id": slug,
                    "transition_mode": transition_mode,
                    "workflow_role": role,
                    "context_frames": context_frames,
                    "shot_size": seg_spec_valid.get("shot_size"),
                    "camera_angle": seg_spec_valid.get("camera_angle"),
                    "camera_movement": seg_spec_valid.get("camera_movement"),
                    "transition_style": seg_spec_valid.get("transition_style"),
                    "dry_run": dry_run,
                },
            )
            clips_per_beat[beat_row.id] = clips_per_beat.get(beat_row.id, 0) + 1
            session.add(clip_row)
            session.flush()

            compiled_prompt = ""
            v31_summary: dict[str, Any] = {}
            try:
                inputs, _, _ = build_inputs(
                    session,
                    clip_row,
                    seg_spec_valid,
                    mode="CONTINUE" if role in ("CONTINUE", "SPEAKER_FIX") else "START",
                    context_frames=context_frames or 5,
                    scene_override=slug,
                )
                inputs["spatial_sides"] = {}
                compiled = compile_checked(seg_spec_valid, inputs)
                compiled_prompt = compiled["prompt"]
                v31_summary = {k: v for k, v in compiled.items() if k != "prompt"}
                flat_key_issues.extend(
                    _validate_flat_prompt(compiled_prompt, seg_spec_valid.get("dialogue_turns") or [], clip_narrator)
                )
            except Exception as exc:
                compiler_errors.append(f"clip {next_idx} ({slug}): {exc}")

            output_clips.append(
                {
                    "clip_index": next_idx,
                    "clip_id": str(clip_row.id),
                    "scene_id": slug,
                    "transition_mode": transition_mode,
                    "workflow_role": role,
                    "context_frames": context_frames,
                    "reason": seg.get("reason"),
                    "speaker_key": seg.get("speaker_key"),
                    "present_subject_keys": seg_spec_valid.get("present_subject_keys"),
                    "dialogue_turns": seg_spec_valid.get("dialogue_turns"),
                    "intentional_vocal_events": seg_spec_valid.get("intentional_vocal_events"),
                    "actions": seg_spec_valid.get("actions"),
                    "camera": seg_spec_valid.get("camera"),
                    "shot_size": seg_spec_valid.get("shot_size"),
                    "camera_angle": seg_spec_valid.get("camera_angle"),
                    "camera_movement": seg_spec_valid.get("camera_movement"),
                    "transition_style": seg_spec_valid.get("transition_style"),
                    "narration_filtered": clip_narrator,
                    "estimated_frames": v31_summary.get("frames") or seg.get("estimated_frames"),
                    "compiled_prompt": compiled_prompt,
                    "v31_summary": v31_summary,
                }
            )
            prev_scene_slug = slug
            prev_speaker_key = seg.get("speaker_key") or prev_speaker_key
            next_idx += 1

    for beat_row in beat_rows_by_slug.values():
        default_budget = max(int(getattr(beat_row, "max_clip_budget", None) or 7), 7)
        beat_count = clips_per_beat.get(beat_row.id, 0)
        required_budget = max(default_budget, beat_count + 2)
        if int(beat_row.max_clip_budget or 0) < required_budget:
            beat_row.max_clip_budget = required_budget

    session.commit()
    return {
        "episode_id": str(episode.id),
        "episode_title": plan.episode_title,
        "summary": plan.summary,
        "dry_run": dry_run,
        "registered_scenes": registered_scenes,
        "extracted_scenes_count": len(plan.scenes),
        "planned_clips_count": len(plan.clips),
        "expanded_clips_count": len(output_clips),
        "clips": output_clips,
        "dirty_sanitizer_audit": {
            "parentheticals_or_cues_routed": len(total_perf_cues),
            "routed_cues_sample": total_perf_cues[:20],
            "vocal_events_routed": list(dict.fromkeys(total_vocals)),
            "narrator_lines_filtered": list(dict.fromkeys(total_narrator_filtered)),
            "dialogue_turns_cleaned": cleaned_turn_total,
        },
        "validation": {
            "schema_valid": not schema_errors,
            "compiler_valid": not compiler_errors,
            "flat_keys_valid": not flat_key_issues,
            "issues": [*schema_errors, *compiler_errors, *flat_key_issues],
        },
    }
