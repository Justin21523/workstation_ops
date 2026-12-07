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
    PromptScene,
    Reference,
)
from h3_studio.planning.h3_prompt_v3.apply import apply_v31
from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error
from h3_studio.planning.schemas import CharacterBlocking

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
    source_note: str = ""


class OptionsRequest(BaseModel):
    """Experiment knobs; the defaults are the production behaviour."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    numbering: Literal["speaking", "roster"] = "speaking"
    reference_audio: Literal["derived", "original"] = "derived"


class EpisodeSettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prompt_compiler: Literal["off", "v3"]
    default_scene_id: str | None = None
    options: OptionsRequest = OptionsRequest()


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
    return {c.name: getattr(item, c.name) for c in item.__table__.columns}


@router.get("/projects/{project_id}/prompt-registry")
def get_registry(project_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        return {
            "characters": [_row(c) for c in session.scalars(select(PromptCharacter).where(PromptCharacter.project_id == project_id))],
            "scenes": [_row(s) for s in session.scalars(select(PromptScene).where(PromptScene.project_id == project_id))],
        }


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
