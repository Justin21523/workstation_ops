import json, pathlib
R = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b/overlay/src/h3_studio")


def sub(path, old, new, count=1):
    p = R / path
    s = p.read_text()
    assert s.count(old) == count, (path, old[:60], s.count(old))
    p.write_text(s.replace(old, new))


# ---- models (new tables only) ----
(R / "db/models.py").write_text((R / "db/models.py").read_text().rstrip("\n") + '''


class PromptCharacter(TimestampMixin, Base):
    """Character registry for the r5-v3.1 prompt compiler (appearance text is draft until the Owner approves it)."""

    __tablename__ = "prompt_characters"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    speaker_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    character_id: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    possessive: Mapped[str] = mapped_column(String(12), nullable=False)
    appearance_text: Mapped[str] = mapped_column(Text, nullable=False)
    identity_marker: Mapped[str] = mapped_column(String(200), nullable=False)
    appearance_status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    picture_reference_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    original_audio_reference_id: Mapped[uuid.UUID | None] = mapped_column()
    derived_audio_reference_id: Mapped[uuid.UUID | None] = mapped_column()
    derived_audio_sha256: Mapped[str | None] = mapped_column(String(64))


class PromptScene(TimestampMixin, Base):
    """Scene registry: only authored descriptions; empty fields stay empty."""

    __tablename__ = "prompt_scenes"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    scene_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    location: Mapped[str] = mapped_column(Text, default="", nullable=False)
    time_of_day: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lighting: Mapped[str] = mapped_column(Text, default="", nullable=False)
    landmarks: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ambience: Mapped[str] = mapped_column(Text, default="", nullable=False)
    people_policy: Mapped[str] = mapped_column(String(16), default="cast_only", nullable=False)
    default_blocking_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reference_image_id: Mapped[uuid.UUID | None] = mapped_column()
    reference_image_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class EpisodePromptSetting(TimestampMixin, Base):
    """Per-Episode opt-in switch. No row = global default (off)."""

    __tablename__ = "episode_prompt_settings"

    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), primary_key=True)
    prompt_compiler: Mapped[str] = mapped_column(String(8), default="off", nullable=False)
    default_scene_id: Mapped[str | None] = mapped_column(String(80))
    options_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ClipPromptRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A recompiled prompt version of one Clip. Older Candidates and prompts are never overwritten."""

    __tablename__ = "clip_prompt_revisions"
    __table_args__ = (UniqueConstraint("clip_id", "revision", name="clip_prompt_revision_number"),)

    clip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    compiler_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_candidate_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(80))
    overrides_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    compile_log_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
''')

# ---- config ----
sub("core/config.py", '    database_filename: str = "project.db"\n',
    '    database_filename: str = "project.db"\n    # r5-v3.1 prompt compiler: Episodes opt in; the global default stays "off".\n'
    '    prompt_compiler: Literal["off", "v3"] = "off"\n    ffprobe_path: Path = Path("/usr/bin/ffprobe")\n')
if "Literal" not in (R / "core/config.py").read_text().split("class ")[0]:
    raise SystemExit("config.py: Literal not imported")

# ---- ClipSpec optional fields (omitted from dumps when unset: unchanged hashes when unused) ----
sub("planning/schemas.py", '    progression_mode: Literal["ADVANCE", "BRIDGE", "EXIT"] = "ADVANCE"\n',
    '    progression_mode: Literal["ADVANCE", "BRIDGE", "EXIT"] = "ADVANCE"\n'
    '    # r5-v3.1 optional authority; omitted from dumps when unset so existing hashes do not change.\n'
    '    scene_id: str | None = Field(default=None, max_length=80, exclude_if=lambda v: v is None)\n'
    '    blocking: tuple[CharacterBlocking, ...] | None = Field(default=None, max_length=8, exclude_if=lambda v: v is None)\n'
    '    shot_plan: Literal["auto", "cut", "continuous_two_shot", "split"] | None = Field(default=None, exclude_if=lambda v: v is None)\n')
sub("planning/schemas.py", "class ClipSpec(BaseModel):\n",
    'class CharacterBlocking(BaseModel):\n    """Start / end screen position of one character."""\n\n'
    '    model_config = ConfigDict(extra="forbid", frozen=True)\n\n    speaker_key: str = Field(min_length=1)\n'
    '    start: Literal["left", "center", "right"]\n    end: Literal["left", "center", "right"] | None = None\n\n\n'
    "class ClipSpec(BaseModel):\n")

# ---- injector: clip length override + flat reference keys ----
sub("workflows/injector.py", "        self._set(api, manifest, \"prompt\", \"value\", request.prompt.strip())\n",
    '        self._set(api, manifest, "prompt", "value", request.prompt.strip())\n'
    '        if request.clip_frames is not None:\n'
    '            if (request.clip_frames - 5) % 17 or "clip_duration" not in manifest.nodes:\n'
    '                raise WorkflowInjectionError("clip length override requires a 17k+5 value and a clip_duration node")\n'
    '            self._set(api, manifest, "clip_duration", "value", request.clip_frames / 24)\n')
sub("workflows/injector.py", '            if video_context is None or audio_context is None:\n                raise WorkflowInjectionError("CONTINUE context values are required")\n\n\ndef _compact',
    '            if video_context is None or audio_context is None:\n                raise WorkflowInjectionError("CONTINUE context values are required")\n'
    '        # ComfyUI Autogrow inputs must use flat dotted keys; a nested form silently drops references (issue #15667).\n'
    '        for key, value in api[str(manifest.nodes["h3_reference"].node_id)]["inputs"].items():\n'
    '            if key.startswith(("ref_images", "ref_audios")) and not (\n'
    '                re.fullmatch(r"ref_images\\.ref_image_\\d+|ref_audios\\.ref_audio_\\d+", key) and isinstance(value, list)\n'
    '            ):\n'
    '                raise WorkflowInjectionError(f"reference input must use a flat key: {key}")\n\n\ndef _compact')
s = (R / "workflows/injector.py").read_text()
if "\nimport re\n" not in s:
    s = s.replace("from __future__ import annotations\n", "from __future__ import annotations\n\nimport re\n", 1)
    (R / "workflows/injector.py").write_text(s)
sub("workflows/injector.py", "class WorkflowInjectionRequest(BaseModel):\n", "class WorkflowInjectionRequest(BaseModel):\n")

# ---- manifests: node 132 becomes an overridable clip length ----
for name in ("h3_start_voicelock", "h3_continue_voicelock_22_22", "h3_continue_voicelock_22_5"):
    p = R / f"resources/workflow_manifests/{name}.json"
    text = p.read_text()
    m = json.loads(text)
    first = next(iter(m["nodes"]))
    anchor = f'"{first}":'
    assert text.count(anchor) >= 1
    i = text.index(anchor, text.index('"nodes"'))
    indent = text[text.rfind("\n", 0, i) + 1:i]
    sep = "\n" + indent if "\n" in text[text.index('"nodes"'):i] else " "
    text = text[:i] + '"clip_duration": {"node_id": 132, "class_type": "PrimitiveFloat"},' + sep + text[i:]
    start = text.index('"clip_duration"', text.index('"controls"'))
    end = text.index("}", start)
    block = text[start:end]
    block = block.replace('"PARTIAL"', '"SUPPORTED"').replace('"overrideable": false', '"overrideable": true').replace('"overrideable":false', '"overrideable":true')
    text = text[:start] + block + text[end:]
    json.loads(text)
    p.write_text(text)
print("core edits ok")
