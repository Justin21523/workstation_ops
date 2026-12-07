"""Registry, Episode switch and recompile endpoints for the r5-v3.1 prompt compiler."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from h3_studio.db.models import (
    Candidate,
    Clip,
    ClipPromptRevision,
    Episode,
    EpisodePromptSetting,
    Project,
    PromptCharacter,
    CandidateSpeechWindow,
    ClipTurnPlan,
    PromptScene,
    Reference,
    VoiceProfile,
    VoiceRosterSetting,
)
from h3_studio.planning.h3_prompt_v3.apply import apply_v31
from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error
from h3_studio.planning.h3_prompt_v3.expansion import expand_clip, planned_runtime
from h3_studio.planning.schemas import CharacterBlocking, ClipSpec
from h3_studio.production.latent_trim import ensure_candidate_trim_latent

router = APIRouter(tags=["prompt-v3"])


class CharacterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    character_id: str = Field(min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=120)
    possessive: Literal["his", "her", "their", "its"]
    appearance_text: str = Field(min_length=1)
    identity_marker: str = Field(min_length=1, max_length=200)
    appearance_status: Literal["draft", "approved"] = "draft"
    picture_reference_id: uuid.UUID
    original_audio_reference_id: uuid.UUID | None = None
    derived_audio_reference_id: uuid.UUID | None = None


class SceneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    location: str = ""
    time_of_day: str = ""
    lighting: str = ""
    landmarks: str = ""
    ambience: str = ""
    people_policy: Literal["empty", "extras_allowed", "cast_only"] = "cast_only"
    default_blocking: dict[str, Literal["left", "center", "right"]] = Field(default_factory=dict)
    reference_image_id: uuid.UUID | None = None
    reference_image_enabled: bool = False
    empty_plate_reference_id: uuid.UUID | None = None
    source_note: str = ""


class OptionsRequest(BaseModel):
    """Experiment knobs; the defaults are the production behaviour."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    numbering: Literal["speaking", "roster"] = "speaking"
    reference_audio: Literal["profile", "derived", "original"] = "profile"
    allow_multi_voice: bool = False   # experiment: one Clip with several voices (the r5-v3.1 shape)
    auto_reroll: bool = False         # test Episodes only: the QC tool may reroll a failed Clip (max 2)
    lead_style: Literal["budget", "breath"] = "budget"   # how a context Clip waits for its context head
    switch_mode: Literal["auto", "legacy", "short", "start"] = "auto"   # how a change of speaker is joined
    same_speaker_context_mode: Literal["short", "legacy"] = "short"    # same-speaker CONTINUE defaults to 5/5
    empty_style: Literal["negative", "positive"] = "positive"   # how an empty scene is described
    trim_continuation: bool = True    # slice continuation latent at F_cut >= speech_out + 0.04s


class EpisodeSettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prompt_compiler: Literal["off", "v3"]
    default_scene_id: str | None = None
    options: OptionsRequest = OptionsRequest()


class VisualStyleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str = Field(default="", max_length=600)
    source_note: str = Field(default="", max_length=200)


class RecompileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_candidate_id: uuid.UUID | None = None
    scene_id: str | None = None
    blocking: tuple[CharacterBlocking, ...] | None = None
    shot_plan: Literal["auto", "cut", "continuous_two_shot", "split"] | None = None


@dataclass(frozen=True, slots=True)
class _Source:
    clip_id: uuid.UUID
    workflow_profile_id: uuid.UUID
    workflow_role: Any
    video_context: int | None
    clip_spec_json: dict[str, Any]
    references: tuple[Any, ...]
    quality_gate_json: dict[str, Any]
    production_contract_json: dict[str, Any] | None
    prompt: str


def _row(item: Any) -> dict[str, Any]:
    data = {c.name: getattr(item, c.name) for c in item.__table__.columns}
    if isinstance(item, PromptScene):
        note = str(getattr(item, "source_note", "") or "").strip().lower()
        data["status"] = "draft" if note.startswith("draft") else "approved"
    return data


@router.get("/projects/{project_id}/prompt-registry")
def get_registry(project_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        return {
            "characters": [_row(c) for c in session.scalars(select(PromptCharacter).where(PromptCharacter.project_id == project_id))],
            "scenes": [_row(s) for s in session.scalars(select(PromptScene).where(PromptScene.project_id == project_id))],
            "visual_style": ((getattr(session.get(Project, project_id), "settings_json", None) or {}).get("visual_style")),
        }


@router.put("/projects/{project_id}/prompt-registry/visual-style")
def put_visual_style(project_id: uuid.UUID, payload: VisualStyleRequest, request: Request) -> dict[str, object]:
    """Project-wide look, written into every compiled prompt. Empty text removes it."""
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project does not exist")
        values = dict(project.settings_json or {})
        text = payload.text.strip()
        if text:
            values["visual_style"] = {"text": text, "source_note": payload.source_note}
        else:
            values.pop("visual_style", None)
        project.settings_json = values
        session.commit()
        return {"visual_style": values.get("visual_style")}


@router.put("/projects/{project_id}/prompt-registry/characters/{speaker_key}")
def put_character(project_id: uuid.UUID, speaker_key: str, payload: CharacterRequest, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, "project does not exist")
        values = payload.model_dump()
        digest = None
        for field in ("picture_reference_id", "original_audio_reference_id", "derived_audio_reference_id"):
            if values[field] is None:
                continue
            reference = session.get(Reference, values[field])
            if reference is None or reference.project_id != project_id:
                raise HTTPException(422, f"{field} is not a reference of this project")
            if field == "derived_audio_reference_id":
                digest = reference.checksum
        row = session.get(PromptCharacter, (project_id, speaker_key))
        if row is None:
            row = PromptCharacter(project_id=project_id, speaker_key=speaker_key)
            session.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        row.derived_audio_sha256 = digest
        session.commit()
        return _row(row)


@router.put("/projects/{project_id}/prompt-registry/scenes/{scene_id}")
def put_scene(project_id: uuid.UUID, scene_id: str, payload: SceneRequest, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, "project does not exist")
        if payload.empty_plate_reference_id is not None:
            plate_ref = session.get(Reference, payload.empty_plate_reference_id)
            if plate_ref is None or plate_ref.project_id != project_id:
                raise HTTPException(422, "empty_plate_reference_id is not a reference of this project")
        row = session.get(PromptScene, (project_id, scene_id))
        if row is None:
            row = PromptScene(project_id=project_id, scene_id=scene_id)
            session.add(row)
        values = payload.model_dump()
        row.default_blocking_json = values.pop("default_blocking")
        for key, value in values.items():
            setattr(row, key, value)
        session.commit()
        return _row(row)


@router.put("/episodes/{episode_id}/prompt-compiler")
def put_episode_setting(episode_id: uuid.UUID, payload: EpisodeSettingRequest, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        if session.get(Episode, episode_id) is None:
            raise HTTPException(404, "episode does not exist")
        row = session.get(EpisodePromptSetting, episode_id)
        if row is None:
            row = EpisodePromptSetting(episode_id=episode_id)
            session.add(row)
        row.prompt_compiler = payload.prompt_compiler
        row.default_scene_id = payload.default_scene_id
        row.options_json = payload.options.model_dump()
        session.commit()
        return _row(row)


@router.post("/clips/{clip_id}/recompile-prompt", status_code=201)
def recompile_prompt(clip_id: uuid.UUID, payload: RecompileRequest, request: Request) -> dict[str, object]:
    """Store a new r5-v3.1 prompt revision for one Clip. Nothing is overwritten and nothing is rendered."""
    from h3_studio.production.candidate_retry import (
        CandidateRerollError,
        _references_from_parent,
        production_contract_input_from_parent,
    )

    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, "clip does not exist")
        query = select(Candidate).where(Candidate.clip_id == clip_id)
        if payload.source_candidate_id:
            query = query.where(Candidate.id == payload.source_candidate_id)
        source = session.scalar(query.order_by(Candidate.candidate_number.desc()).limit(1))
        if source is None or source.workflow_profile_id is None:
            raise HTTPException(409, "clip has no source candidate to recompile")
        overrides = {k: v for k, v in payload.model_dump(mode="json").items() if k in ("blocking", "shot_plan") and v}
        try:
            applied = apply_v31(
                session,
                _Source(
                    clip_id=clip_id, workflow_profile_id=source.workflow_profile_id, workflow_role=None,
                    video_context=source.video_context, clip_spec_json=dict(source.clip_spec_json),
                    references=_references_from_parent(source), quality_gate_json=dict(source.qc_review_json or {}),
                    production_contract_json=production_contract_input_from_parent(source), prompt=source.final_prompt or "",
                ),
                overrides=overrides,
                scene_override=payload.scene_id,
            )
        except (V31Error, CandidateRerollError) as exc:
            raise HTTPException(422, str(exc)) from exc
        latest = session.scalar(select(ClipPromptRevision.revision).where(ClipPromptRevision.clip_id == clip_id)
                                .order_by(ClipPromptRevision.revision.desc()).limit(1))
        revision = ClipPromptRevision(
            clip_id=clip_id, revision=(latest or 0) + 1, compiler_version=COMPILER_VERSION, source_candidate_id=source.id,
            scene_id=payload.scene_id, overrides_json=overrides, prompt=applied.prompt,
            prompt_sha256=applied.quality_gate_json["prompt_sha256"], compile_log_json=applied.quality_gate_json["v31"],
        )
        session.add(revision)
        session.commit()
        return {"clip_id": str(clip_id), "revision": revision.revision, "compiler_version": COMPILER_VERSION,
                "source_candidate_id": str(source.id), "prompt_sha256": revision.prompt_sha256, "prompt": revision.prompt,
                "compile": revision.compile_log_json}


class ExpandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    spec: ClipSpec


def _plan_rows(plans: list) -> list[dict[str, Any]]:
    return [{"clip_id": str(p.clip_id), "segment_index": p.segment_index, "segment_count": p.segment_count,
             "workflow_role": p.workflow_role, "speaker_key": p.speaker_key, "estimated_frames": p.estimated_frames,
             "reason": p.reason, "spec": p.spec_json} for p in plans]


@router.post("/clips/{clip_id}/expand-turns")
def expand_turns(clip_id: uuid.UUID, payload: ExpandRequest, request: Request) -> dict[str, object]:
    """turn_split / duration_split by the backend. Nothing is rendered."""
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, "clip does not exist")
        try:
            plans = expand_clip(session, clip, payload.spec.model_dump(mode="json"))
        except V31Error as exc:
            raise HTTPException(422, str(exc)) from exc
        session.commit()
        return {"segments": _plan_rows(plans), "runtime": planned_runtime(session, clip.episode_id)}


@router.post("/clips/{clip_id}/revert-prompt-revision")
def revert_revision(clip_id: uuid.UUID, request: Request) -> dict[str, object]:
    """Deactivate the newest active prompt revision (rows are kept)."""
    with request.app.state.session_factory() as session:
        active = list(session.scalars(select(ClipPromptRevision).where(
            ClipPromptRevision.clip_id == clip_id, ClipPromptRevision.active.is_(True))
            .order_by(ClipPromptRevision.revision.desc())))
        if not active:
            raise HTTPException(409, "clip has no active prompt revision")
        active[0].active = False
        session.commit()
        return {"clip_id": str(clip_id), "reverted_revision": active[0].revision,
                "active_revision": active[1].revision if len(active) > 1 else None}


class VoiceProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    character_id: str = Field(min_length=1, max_length=80)
    generation_reference_id: uuid.UUID
    qc_centroid_path: str = Field(min_length=1)
    qc_centroid_sha256: str = Field(min_length=64, max_length=64)
    grade: Literal["A", "B", "C"]
    source_sha256: tuple[str, ...] = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)
    margin_threshold: float = Field(gt=0, lt=1)
    roster: dict[str, Any] = Field(default_factory=dict)


@router.get("/projects/{project_id}/voice-profiles")
def get_voice_profiles(project_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        roster = session.get(VoiceRosterSetting, project_id)
        return {"profiles": [_row(p) for p in session.scalars(select(VoiceProfile).where(VoiceProfile.project_id == project_id)
                                                              .order_by(VoiceProfile.character_id, VoiceProfile.version))],
                "margin_threshold": roster.margin_threshold if roster else None,
                "roster": roster.roster_json if roster else {}}


@router.post("/projects/{project_id}/voice-profiles", status_code=201)
def add_voice_profile(project_id: uuid.UUID, payload: VoiceProfileRequest, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        reference = session.get(Reference, payload.generation_reference_id)
        if session.get(Project, project_id) is None or reference is None or reference.project_id != project_id:
            raise HTTPException(422, "unknown project or generation reference")
        rows = list(session.scalars(select(VoiceProfile).where(
            VoiceProfile.project_id == project_id, VoiceProfile.character_id == payload.character_id)))
        for row in rows:
            row.active = False
        profile = VoiceProfile(
            project_id=project_id, character_id=payload.character_id, version=1 + max((r.version for r in rows), default=0),
            generation_reference_id=payload.generation_reference_id, qc_centroid_path=payload.qc_centroid_path,
            qc_centroid_sha256=payload.qc_centroid_sha256, grade=payload.grade,
            source_sha256_json=list(payload.source_sha256), details_json=payload.details, active=True)
        session.add(profile)
        roster = session.get(VoiceRosterSetting, project_id) or VoiceRosterSetting(project_id=project_id)
        roster.margin_threshold, roster.roster_json = payload.margin_threshold, payload.roster
        session.add(roster)
        session.commit()
        return _row(profile)


@router.post("/projects/{project_id}/voice-profiles/{character_id}/rollback")
def rollback_voice_profile(project_id: uuid.UUID, character_id: str, request: Request) -> dict[str, object]:
    """Activate the version before the active one (none left -> the registry reference is used again)."""
    with request.app.state.session_factory() as session:
        rows = list(session.scalars(select(VoiceProfile).where(
            VoiceProfile.project_id == project_id, VoiceProfile.character_id == character_id).order_by(VoiceProfile.version)))
        current = next((r for r in rows if r.active), None)
        if current is None:
            raise HTTPException(409, "no active voice profile")
        current.active = False
        earlier = [r for r in rows if r.version < current.version]
        if earlier:
            earlier[-1].active = True
        session.commit()
        return {"deactivated_version": current.version, "active_version": earlier[-1].version if earlier else None}


class SpeechWindowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    speech_in: float = Field(ge=0)
    speech_out: float = Field(gt=0)
    words: tuple[dict[str, Any], ...] = Field(min_length=1)


@router.put("/candidates/{candidate_id}/speech-window")
def put_speech_window(candidate_id: uuid.UUID, payload: SpeechWindowRequest, request: Request) -> dict[str, object]:
    """ASR word timestamps measured on the rendered video."""
    if payload.speech_out <= payload.speech_in:
        raise HTTPException(422, "speech_out must be after speech_in")
    with request.app.state.session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(404, "candidate does not exist")
        row = session.get(CandidateSpeechWindow, candidate_id) or CandidateSpeechWindow(candidate_id=candidate_id)
        row.speech_in, row.speech_out, row.words_json = payload.speech_in, payload.speech_out, list(payload.words)
        row.voice_profiles_json = dict(((candidate.qc_review_json or {}).get("v31_inputs") or {}).get("voice_profiles") or {})
        session.add(row)
        session.flush()
        ensure_candidate_trim_latent(
            session, candidate, speech_out=payload.speech_out, settings=request.app.state.settings
        )
        session.commit()
        data = _row(row)
        trim_meta = (candidate.output_metadata_json or {}).get("trim_metadata") or {}
        if isinstance(trim_meta, dict):
            data["source_context_frames"] = trim_meta.get("source_context_frames")
            data["trim_cut_mp4_frames"] = trim_meta.get("trim_cut_mp4_frames")
        return data


@router.get("/episodes/{episode_id}/turn-plan")
def get_turn_plan(episode_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        plans = list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.episode_id == episode_id)
                                     .order_by(ClipTurnPlan.group_id, ClipTurnPlan.segment_index)))
        return {"segments": _plan_rows(plans), "runtime": planned_runtime(session, episode_id)}
