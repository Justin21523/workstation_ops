import pathlib
def sub(path, old, new, count=1):
    p = pathlib.Path(path); s = p.read_text(); assert old in s, (path, old[:70]); p.write_text(s.replace(old, new, count))
S = "src/h3_studio/"
C = S + "planning/h3_prompt_v3/compiler.py"
sub(C, '''        key = char["speaker_key"]
        if key in authored:''', '''        key = char["speaker_key"]
        spatial = inputs.get("spatial_sides") or {}
        if key not in authored and spatial.get(key):
            blocking[key], source[key] = {"start": spatial[key], "end": spatial[key]}, "spatial_blocking"
            continue
        if key in authored:''')

pathlib.Path(S + "db/models.py").open("a").write('''

class VoiceProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One versioned set of voice assets for a character, produced by voice-intake. Old versions are kept."""

    __tablename__ = "voice_profiles"
    __table_args__ = (UniqueConstraint("project_id", "character_id", "version", name="voice_profile_version"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    character_id: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_reference_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    qc_centroid_path: Mapped[str] = mapped_column(Text, nullable=False)
    qc_centroid_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
    source_sha256_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class VoiceRosterSetting(TimestampMixin, Base):
    """Roster-level QC calibration, recomputed by voice-intake whenever a character changes."""

    __tablename__ = "voice_roster_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    margin_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    roster_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CandidateSpeechWindow(TimestampMixin, Base):
    """Speech in/out measured by ASR on the rendered video; used only to trim assembly output."""

    __tablename__ = "candidate_speech_windows"

    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True)
    speech_in: Mapped[float] = mapped_column(Float, nullable=False)
    speech_out: Mapped[float] = mapped_column(Float, nullable=False)
    words_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    voice_profiles_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ClipTurnPlan(TimestampMixin, Base):
    """One speaking-turn segment produced by the backend expansion of a ClipSpec."""

    __tablename__ = "clip_turn_plans"

    clip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    group_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    workflow_role: Mapped[str] = mapped_column(String(16), nullable=False)
    speaker_key: Mapped[str | None] = mapped_column(String(40))
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    estimated_frames: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(40), nullable=False)
''')
sub(S + "db/models.py", "    compile_log_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)\n\n\nclass VoiceProfile",
    "    compile_log_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)\n    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)\n\n\nclass VoiceProfile")
src = pathlib.Path(S + "db/models.py").read_text()
head = src.split("class Base")[0]
for name in ("Boolean", "Float"):
    assert name in head, f"models.py does not import {name}"

pathlib.Path("migrations/versions/h7i8j9k0l1m2_voice_profiles_turns.py").write_text('''"""Add voice profiles, roster calibration, speech windows, turn plans, and an active flag on prompt revisions.

Additive only. Downgrade drops the four new tables and the one new column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "h7i8j9k0l1m2"
down_revision: str | None = "g6h7i8j9k0l1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stamps() -> list[sa.Column]:
    return [sa.Column(n, sa.DateTime(), server_default=sa.func.now(), nullable=False) for n in ("created_at", "updated_at")]


def _fk(name: str, table: str, **kw) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), **kw)


def upgrade() -> None:
    op.create_table(
        "voice_profiles", sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("project_id", "projects", nullable=False),
        sa.Column("character_id", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("generation_reference_id", sa.Uuid(), nullable=False),
        sa.Column("qc_centroid_path", sa.Text(), nullable=False),
        sa.Column("qc_centroid_sha256", sa.String(64), nullable=False),
        sa.Column("grade", sa.String(1), nullable=False),
        sa.Column("source_sha256_json", sa.JSON(), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("project_id", "character_id", "version", name="voice_profile_version"),
    )
    op.create_index("ix_voice_profiles_project_id", "voice_profiles", ["project_id"])
    op.create_table(
        "voice_roster_settings", _fk("project_id", "projects", primary_key=True),
        sa.Column("margin_threshold", sa.Float(), nullable=False),
        sa.Column("roster_json", sa.JSON(), nullable=False), *_stamps(),
    )
    op.create_table(
        "candidate_speech_windows", _fk("candidate_id", "candidates", primary_key=True),
        sa.Column("speech_in", sa.Float(), nullable=False), sa.Column("speech_out", sa.Float(), nullable=False),
        sa.Column("words_json", sa.JSON(), nullable=False), sa.Column("voice_profiles_json", sa.JSON(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "clip_turn_plans", _fk("clip_id", "clips", primary_key=True), _fk("episode_id", "episodes", nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("segment_index", sa.Integer(), nullable=False), sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("workflow_role", sa.String(16), nullable=False), sa.Column("speaker_key", sa.String(40)),
        sa.Column("spec_json", sa.JSON(), nullable=False), sa.Column("estimated_frames", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False), *_stamps(),
    )
    op.create_index("ix_clip_turn_plans_episode_id", "clip_turn_plans", ["episode_id"])
    op.add_column("clip_prompt_revisions", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("clip_prompt_revisions") as batch:
        batch.drop_column("active")
    op.drop_index("ix_clip_turn_plans_episode_id", table_name="clip_turn_plans")
    op.drop_table("clip_turn_plans")
    op.drop_table("candidate_speech_windows")
    op.drop_table("voice_roster_settings")
    op.drop_index("ix_voice_profiles_project_id", table_name="voice_profiles")
    op.drop_table("voice_profiles")
''')

A = S + "planning/h3_prompt_v3/apply.py"
sub(A, '''    Reference,
    WorkflowProfile,
)''', '''    Reference,
    VoiceProfile,
    WorkflowProfile,
)''')
sub(A, "from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error, compile_v31",
       "from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error, compile_v31")
sub(A, '''    return session.scalar(select(ClipPromptRevision).where(ClipPromptRevision.clip_id == clip_id)
                          .order_by''', '''    return session.scalar(select(ClipPromptRevision)
                          .where(ClipPromptRevision.clip_id == clip_id, ClipPromptRevision.active.is_(True))
                          .order_by''')
sub(A, '''    use_original = settings.get("reference_audio") == "original"
    voices: dict[str, Reference] = {}
    for char in characters:
        ref_id = char.original_audio_reference_id if use_original else char.derived_audio_reference_id''', '''    source = settings.get("reference_audio") or "profile"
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
                profiles[char.speaker_key] = {"id": str(profile.id), "version": profile.version, "grade": profile.grade}''')
sub(A, '''        "mode": mode,
        "planned_frames": TEMPLATE_FRAMES,''', '''        "compiler": COMPILER_VERSION,
        "voice_profiles": profiles,
        "mode": mode,
        "planned_frames": TEMPLATE_FRAMES,''')
sub(A, '''        "settings": {"numbering": settings.get("numbering") or "speaking", "allow_long_reference": use_original},''', '''        "settings": {"numbering": settings.get("numbering") or "speaking", "allow_long_reference": use_original,
                     "allow_multi_voice": bool(settings.get("allow_multi_voice"))},''')
sub(A, '''    inputs, characters, voices = build_inputs(session, clip, spec, mode="CONTINUE" if continues else "START",
                                              context_frames=request.video_context or 22, scene_override=scene_override)''', '''    inputs, characters, voices = build_inputs(session, clip, spec, mode="CONTINUE" if continues else "START",
                                              context_frames=request.video_context or 22, scene_override=scene_override)
    inputs["spatial_sides"] = spatial_sides(spec)''')
sub(A, '''def compile_checked(spec: dict, inputs: dict) -> dict:''', '''def spatial_sides(spec: dict) -> dict[str, str]:
    """ClipSpec spatial_blocking (selected by subject_index) -> screen side per speaker_key."""
    keys = {b.get("subject_index"): b.get("speaker_key") for b in spec.get("bindings") or []}
    sides = {}
    for item in spec.get("spatial_blocking") or []:
        zone = str(item.get("horizontal_zone") or "").upper()
        side = next((s for s in ("left", "right", "center") if s.upper() in zone), None)
        if side and keys.get(item.get("subject_index")):
            sides[keys[item["subject_index"]]] = side
    return sides


def compile_checked(spec: dict, inputs: dict) -> dict:''')
sub(A, '''    result = H3ExecutionPromptResult(
        version=COMPILER_VERSION, prompt_profile=COMPILER_VERSION,''', '''    result = H3ExecutionPromptResult(
        version=compiled["compiler_version"], prompt_profile=compiled["compiler_version"],''')
sub(A, '''        "prompt_profile": COMPILER_VERSION, "prompt_sha256"''', '''        "prompt_profile": compiled["compiler_version"], "prompt_sha256"''')
sub(A, '''        "h3_prompt_semantic_coverage": {"profile": COMPILER_VERSION, "violations": []},
        "h3_prompt_contract_audit": {"profile": COMPILER_VERSION, "checked_at_submission": True},
        "h3_prompt_provenance": {"h3_prompt_mode": result.mode, "official_prompt_spec_version": COMPILER_VERSION},''', '''        "h3_prompt_semantic_coverage": {"profile": compiled["compiler_version"], "violations": []},
        "h3_prompt_contract_audit": {"profile": compiled["compiler_version"], "checked_at_submission": True},
        "h3_prompt_provenance": {"h3_prompt_mode": result.mode, "official_prompt_spec_version": compiled["compiler_version"]},''')

R = S + "api/routes/prompt_v3.py"
sub(R, '''    reference_audio: Literal["derived", "original"] = "derived"''', '''    reference_audio: Literal["profile", "derived", "original"] = "profile"
    allow_multi_voice: bool = False   # experiment: one Clip with several voices (the r5-v3.1 shape)''')

pathlib.Path(S + "planning/h3_prompt_v3/expansion.py").write_text('''"""Backend turn expansion: one multi-voice ClipSpec becomes a run of PLANNED Clips with stored per-turn specs."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, PromptCharacter
from h3_studio.domain.enums import ClipStatus
from h3_studio.planning.h3_prompt_v3.apply import uses_v31
from h3_studio.planning.h3_prompt_v3.compiler import FPS, V31Error
from h3_studio.planning.h3_prompt_v3.turns import expand_spec


def turn_plan(session: Session, clip_id: uuid.UUID) -> ClipTurnPlan | None:
    return session.get(ClipTurnPlan, clip_id)


def expand_clip(session: Session, clip: Clip, spec: dict) -> list[ClipTurnPlan]:
    """Create the segment Clips after ``clip``. Returns [] when the switch is off or one Clip is enough."""
    if not uses_v31(session, clip.id):
        return []
    existing = turn_plan(session, clip.id)
    if existing is not None:
        return list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.group_id == existing.group_id)
                                    .order_by(ClipTurnPlan.segment_index)))
    characters = [{"speaker_key": c.speaker_key, "name": c.display_name} for c in session.scalars(
        select(PromptCharacter).where(PromptCharacter.project_id == clip.episode.project_id))]
    segments = expand_spec(spec, characters)
    if len(segments) < 2:
        return []
    last_index = session.scalar(select(func.max(Clip.clip_index)).where(Clip.episode_id == clip.episode_id))
    if clip.clip_index != last_index:
        raise V31Error("EXPANSION_NEEDS_LAST_CLIP", "turn expansion appends Clips, so the Clip must be the Episode's last one")
    if session.scalar(select(func.count(Candidate.id)).where(Candidate.clip_id == clip.id)):
        raise V31Error("EXPANSION_AFTER_RENDER", "the Clip already has a Candidate")
    group = uuid.uuid4()
    clips = [clip]
    for offset in range(1, len(segments)):
        item = Clip(episode_id=clip.episode_id, clip_index=clip.clip_index + offset, act_id=clip.act_id,
                    scene_id=clip.scene_id, beat_id=clip.beat_id, status=ClipStatus.PLANNED, purpose=clip.purpose)
        session.add(item)
        clips.append(item)
    session.flush()
    plans = []
    for index, (target, segment) in enumerate(zip(clips, segments), 1):
        plan = ClipTurnPlan(clip_id=target.id, episode_id=clip.episode_id, group_id=group, segment_index=index,
                            segment_count=len(segments), workflow_role=segment["role"], speaker_key=segment["speaker_key"],
                            spec_json=segment["spec"], estimated_frames=segment["estimated_frames"], reason=segment["reason"])
        session.add(plan)
        plans.append(plan)
    session.flush()
    return plans


def planned_runtime(session: Session, episode_id: uuid.UUID) -> dict:
    """Runtime estimate of expanded Clips from their real frame counts (context frames are trimmed from the output)."""
    rows = list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.episode_id == episode_id)))
    seconds = {r.clip_id: (r.estimated_frames - (22 if r.workflow_role in ("CONTINUE", "SPEAKER_FIX") else 0)) / FPS for r in rows}
    accepted = set(session.scalars(select(Clip.id).where(Clip.episode_id == episode_id, Clip.status == ClipStatus.ACCEPTED)))
    return {"turn_clips": len(rows), "estimated_seconds": round(sum(seconds.values()), 3),
            "pending_seconds": round(sum(v for k, v in seconds.items() if k not in accepted), 3)}
''')

pathlib.Path(R).open("a").write('''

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
        session.commit()
        return _row(row)


@router.get("/episodes/{episode_id}/turn-plan")
def get_turn_plan(episode_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        plans = list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.episode_id == episode_id)
                                     .order_by(ClipTurnPlan.group_id, ClipTurnPlan.segment_index)))
        return {"segments": _plan_rows(plans), "runtime": planned_runtime(session, episode_id)}
''')
sub(R, '''    PromptScene,
    Reference,
)''', '''    CandidateSpeechWindow,
    ClipTurnPlan,
    PromptScene,
    Reference,
    VoiceProfile,
    VoiceRosterSetting,
)''')
sub(R, "from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error\nfrom h3_studio.planning.schemas import CharacterBlocking",
       "from h3_studio.planning.h3_prompt_v3.compiler import COMPILER_VERSION, V31Error\nfrom h3_studio.planning.h3_prompt_v3.expansion import expand_clip, planned_runtime\nfrom h3_studio.planning.schemas import CharacterBlocking, ClipSpec")

P = S + "api/routes/planning.py"
sub(P, "from h3_studio.planning.h3_prompt_v3.apply import link_planned, maybe_apply_v31, promote_planned, uses_v31\n",
       "from h3_studio.planning.h3_prompt_v3.apply import link_planned, maybe_apply_v31, promote_planned, uses_v31\nfrom h3_studio.planning.h3_prompt_v3.expansion import expand_clip, turn_plan\n")
# manual route: a turn segment's role comes from its stored plan
sub(P, '''            transition_mode = story_packet.scene_transition_authority

            profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
            selection = resolve_candidate_workflow(
                clip.episode.project,
                clip.episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
                scene_transition_mode=transition_mode,
            )
''', '''            transition_mode = story_packet.scene_transition_authority
            segment = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
            segment_role = segment.workflow_role if segment is not None and segment.segment_index > 1 else None
            if segment_role == "START":
                transition_mode = SceneTransitionMode.NEW_SCENE_REESTABLISH
            elif segment_role is not None:
                transition_mode = SceneTransitionMode.SAME_SCENE_CONTINUATION

            profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
            selection = resolve_candidate_workflow(
                clip.episode.project,
                clip.episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
                scene_transition_mode=transition_mode,
                retry_action=RetryAction.SPEAKER_FIX_5CTX if segment_role == "SPEAKER_FIX" else None,
            )
''')
# auto-plan path: expand the planned spec, then prepare this Clip with its own segment
sub(P, '''                    with compiler_owns_timing(uses_v31(session, clip.id)):
                        generation_request = await build_candidate_generation_request(
                            clip_id=clip.id,''', '''                    segments = expand_clip(session, clip, planned.clip_spec.model_dump(mode="json"))
                    stored = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
                    if stored is not None:
                        planned.clip_spec = ClipSpec.model_validate(stored.spec_json)
                        if stored.segment_index > 1 and stored.workflow_role == "SPEAKER_FIX":
                            selection = resolve_candidate_workflow(
                                episode.project, episode, clip_index=clip.clip_index, profiles=profiles, session=session,
                                retry_action=RetryAction.SPEAKER_FIX_5CTX)
                            profile = selection.profile
                    with compiler_owns_timing(uses_v31(session, clip.id)):
                        generation_request = await build_candidate_generation_request(
                            clip_id=clip.id,''')

