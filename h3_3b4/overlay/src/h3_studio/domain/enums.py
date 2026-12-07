from enum import StrEnum


class ClipStatus(StrEnum):
    PLANNED = "PLANNED"
    PROMPT_READY = "PROMPT_READY"
    GENERATING = "GENERATING"
    REVIEW_PENDING = "REVIEW_PENDING"
    ACCEPTED = "ACCEPTED"
    BLOCKED = "BLOCKED"


class CandidateStatus(StrEnum):
    PLANNED = "PLANNED"
    PREPARED = "PREPARED"
    QUEUED = "QUEUED"
    GENERATING = "GENERATING"
    RENDERED = "RENDERED"
    REVIEW_PENDING = "REVIEW_PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    ABORTED = "ABORTED"


class ProductionStatus(StrEnum):
    IDLE = "IDLE"
    PLANNING = "PLANNING"
    PROMPT_VALIDATION = "PROMPT_VALIDATION"
    READY_TO_RENDER = "READY_TO_RENDER"
    QUEUED = "QUEUED"
    GENERATING = "GENERATING"
    RENDER_COMPLETE = "RENDER_COMPLETE"
    REVIEW_PENDING = "REVIEW_PENDING"
    APPROVING = "APPROVING"
    REJECTED = "REJECTED"
    RETRYING = "RETRYING"
    PAUSED = "PAUSED"
    ERROR = "ERROR"
    COMPLETE = "COMPLETE"


class RenderJobStatus(StrEnum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    SUBMITTED = "SUBMITTED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


class RetryAction(StrEnum):
    REROLL = "REROLL"
    REWRITE = "REWRITE"
    SPEAKER_FIX_5CTX = "SPEAKER_FIX_5CTX"
    MANUAL_EDIT = "MANUAL_EDIT"
    ROLLBACK = "ROLLBACK"


class FailureDomain(StrEnum):
    """Operational attribution for a routed production failure.

    This is reporting taxonomy only. It never changes canonical authority,
    retry action, retry budget, or the failure code itself.
    """

    SOFTWARE_PLANNING_FAILURE = "SOFTWARE_PLANNING_FAILURE"
    H3_MODEL_ADHERENCE_FAILURE = "H3_MODEL_ADHERENCE_FAILURE"


class FailureOrigin(StrEnum):
    """LF2-R4T-F14-Q4: a second, more precise, orthogonal attribution axis
    on top of ``FailureDomain``. Answers "where did the failure originate"
    rather than F14-E's coarser retry-domain rollup. Reporting taxonomy
    only -- never changes canonical authority, retry action, retry budget,
    or the failure code itself. See ``failure_router.py``'s
    ``base_failure_origin_for_code``/``resolve_failure_origin``.
    """

    PLANNING_SOFTWARE = "PLANNING_SOFTWARE"
    PLANNING_MODEL_OUTPUT = "PLANNING_MODEL_OUTPUT"
    EXECUTION_INFRASTRUCTURE = "EXECUTION_INFRASTRUCTURE"
    H3_MODEL_ADHERENCE = "H3_MODEL_ADHERENCE"
    # A deterministic, VALID production limitation (e.g. genuine Episode
    # runtime infeasibility) -- never used for an exception or a bug. Must
    # never inflate a software-defect rate.
    PRODUCTION_CONSTRAINT = "PRODUCTION_CONSTRAINT"


class FailureOriginBasis(StrEnum):
    """How a ``FailureOrigin`` value was actually resolved -- honest
    provenance for the attribution itself, never a numerical confidence
    score, never an LLM judgment. Only values a real code path actually
    produces are used."""

    DETERMINISTIC_FAILURE_CODE_MAPPING = "DETERMINISTIC_FAILURE_CODE_MAPPING"
    DETERMINISTIC_RUNTIME_ALIAS_MAPPING = "DETERMINISTIC_RUNTIME_ALIAS_MAPPING"
    STRUCTURED_FAILURE_SUBREASON = "STRUCTURED_FAILURE_SUBREASON"
    EXECUTION_STATUS = "EXECUTION_STATUS"
    POST_RENDER_DETERMINISTIC_CHECK = "POST_RENDER_DETERMINISTIC_CHECK"
    PROXY_EVALUATOR = "PROXY_EVALUATOR"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class ReviewReason(StrEnum):
    IDENTITY_DRIFT = "IDENTITY_DRIFT"
    VOICE_IDENTITY = "VOICE_IDENTITY"
    WRONG_SPEAKER = "WRONG_SPEAKER"
    UNEXPECTED_SPEECH = "UNEXPECTED_SPEECH"
    SPEAKER_CARRYOVER = "SPEAKER_CARRYOVER"
    LIP_SYNC_ISSUE = "LIP_SYNC_ISSUE"
    MOUTH_MISMATCH = "MOUTH_MISMATCH"
    CONTINUITY_BREAK = "CONTINUITY_BREAK"
    STORY_BEAT_INCONSISTENCY = "STORY_BEAT_INCONSISTENCY"
    MOTION_CAMERA_PROBLEM = "MOTION_CAMERA_PROBLEM"
    VISUAL_GLITCH = "VISUAL_GLITCH"
    AUDIO_NOISE = "AUDIO_NOISE"
    # F8 Section 24: the completion matrix's canonical reject-reason list
    # also requires these two, previously only implied by QC failure codes.
    DIALOGUE_TRUNCATED = "DIALOGUE_TRUNCATED"
    TEMPORAL_DRIFT = "TEMPORAL_DRIFT"
    OTHER = "OTHER"


REVIEW_REASON_LABELS: dict[ReviewReason, str] = {
    ReviewReason.IDENTITY_DRIFT: "Identity Drift",
    ReviewReason.VOICE_IDENTITY: "Voice Identity",
    ReviewReason.WRONG_SPEAKER: "Wrong Speaker",
    ReviewReason.UNEXPECTED_SPEECH: "Unexpected Speech",
    ReviewReason.SPEAKER_CARRYOVER: "Speaker Carryover",
    ReviewReason.LIP_SYNC_ISSUE: "Lip-Sync Issue",
    ReviewReason.MOUTH_MISMATCH: "Mouth Mismatch",
    ReviewReason.CONTINUITY_BREAK: "Continuity Break",
    ReviewReason.STORY_BEAT_INCONSISTENCY: "Story / Beat Inconsistency",
    ReviewReason.MOTION_CAMERA_PROBLEM: "Motion / Camera Problem",
    ReviewReason.VISUAL_GLITCH: "Visual Glitch",
    ReviewReason.AUDIO_NOISE: "Audio Noise",
    ReviewReason.DIALOGUE_TRUNCATED: "Dialogue Truncated",
    ReviewReason.TEMPORAL_DRIFT: "Temporal Drift",
    ReviewReason.OTHER: "Other",
}


class ReferenceMediaType(StrEnum):
    IMAGE = "IMAGE"
    AUDIO = "AUDIO"
    VIDEO = "VIDEO"
    VIDEO_AUDIO = "VIDEO_AUDIO"


class ReferenceSlotKind(StrEnum):
    PICTURE = "PICTURE"
    AUDIO = "AUDIO"
    VIDEO = "VIDEO"
    VIDEO_AUDIO = "VIDEO_AUDIO"


class SpeechDeliveryIntent(StrEnum):
    """Typed rate authority for a dialogue turn's spoken pace.

    Distinct from the free-text ``delivery`` tag tuple, which remains
    available for non-rate qualities (tone/emotion/volume/style). When
    set on a turn, this is the exclusive rate authority for that turn --
    legacy substring matching against ``delivery`` tags for pace is not
    also applied.
    """

    SLOW_DELIBERATE = "SLOW_DELIBERATE"
    NATURAL = "NATURAL"
    FAST_URGENT = "FAST_URGENT"


class SpeechRate(StrEnum):
    """Pure playback-rate authority for newly authored dialogue.

    ``SpeechDeliveryIntent`` is retained for persisted legacy proposals, but
    its historical values combine pace with an emotional adjective.  New
    production authority uses this independent axis; performance, subtext,
    and free-text delivery remain the emotional/acting authority.
    """

    SLOW = "SLOW"
    NATURAL = "NATURAL"
    FAST = "FAST"


class WorkflowMode(StrEnum):
    START = "START"
    CONTINUE = "CONTINUE"


class SceneTransitionMode(StrEnum):
    """Backend-owned generation-state transition authority."""

    SAME_SCENE_CONTINUATION = "SAME_SCENE_CONTINUATION"
    SAME_SCENE_NEW_SHOT = "SAME_SCENE_NEW_SHOT"
    NEW_SCENE_REESTABLISH = "NEW_SCENE_REESTABLISH"


class TransitionAuthorityProvenance(StrEnum):
    """Provenance tracking for resolved scene transition authority."""

    EXPLICIT_STORY = "EXPLICIT_STORY"
    LEGACY_LOCATION_FALLBACK = "LEGACY_LOCATION_FALLBACK"


class WorkflowRole(StrEnum):
    """A concrete role within a workflow family, never a template filename."""

    START = "START"
    CONTINUE = "CONTINUE"
    SPEAKER_FIX = "SPEAKER_FIX"
    # F8: Experimentally validated silent-safe continuation profile.
    # Must NOT be used for speaking Clips.  Registered only when a controlled
    # acceptance experiment proves it safe.
    SILENT_CONTINUE_SAFE = "SILENT_CONTINUE_SAFE"


class StoryUnitStatus(StrEnum):
    PLANNED = "PLANNED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"


class PlanningRevisionType(StrEnum):
    EPISODE_BIBLE = "EPISODE_BIBLE"
    ACT_PLAN = "ACT_PLAN"
    SCENE_PLAN = "SCENE_PLAN"
    BEAT_PLAN = "BEAT_PLAN"
    STORY_PACKET = "STORY_PACKET"
    CLIP_SPEC = "CLIP_SPEC"
    FULL_STORY_PLAN = "FULL_STORY_PLAN"


class PlanningRevisionStatus(StrEnum):
    PROPOSED = "PROPOSED"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"


class StoryEventType(StrEnum):
    BIBLE_UPDATED = "BIBLE_UPDATED"
    HIERARCHY_REVISION_CONFIRMED = "HIERARCHY_REVISION_CONFIRMED"
    HIERARCHY_REVISION_REJECTED = "HIERARCHY_REVISION_REJECTED"
    MEMORY_PROPOSED = "MEMORY_PROPOSED"
    MEMORY_CONFIRMED = "MEMORY_CONFIRMED"
    MEMORY_REJECTED = "MEMORY_REJECTED"
    CANDIDATE_RENDERED = "CANDIDATE_RENDERED"
    CANDIDATE_REJECTED = "CANDIDATE_REJECTED"
    CANDIDATE_APPROVED = "CANDIDATE_APPROVED"
    CANONICAL_STATE_UPDATED = "CANONICAL_STATE_UPDATED"
    PACING_EVALUATED = "PACING_EVALUATED"
    MANUAL_OVERRIDE = "MANUAL_OVERRIDE"
    # LF2-R4T-F14-B3-1: one generic event carrying a versioned, strictly
    # typed CanonicalMemoryDeltaEventPayloadV1 (story/schemas.py). See
    # docs/LF2-R4T-F14-B3-1-ACCEPTANCE-REPORT.md sec. 8 for why a single
    # generic type was chosen over one StoryEventType per delta kind
    # (avoids a future migration per new narrative-state concept).
    MEMORY_DELTA_CONFIRMED = "MEMORY_DELTA_CONFIRMED"


class StoryActorType(StrEnum):
    HUMAN = "HUMAN"
    LLM = "LLM"
    SYSTEM = "SYSTEM"


class StoryChangeDimension(StrEnum):
    GOAL = "GOAL"
    PROBLEM = "PROBLEM"
    INFORMATION = "INFORMATION"
    LOCATION = "LOCATION"
    EMOTION = "EMOTION"
    RELATIONSHIP = "RELATIONSHIP"
    DECISION = "DECISION"
    CONSEQUENCE = "CONSEQUENCE"


# ---------------------------------------------------------------------------
# F8 — Audio Authority & Story-State Closure
# ---------------------------------------------------------------------------


class AudioOutputPolicy(StrEnum):
    """Application-owned audio mode for one Clip.

    H3_NATIVE_SPEECH      — normal generative audio; Whisper gates adherence.
    H3_SILENT_GENERATIVE  — H3 runs without any speech input; VAD/Whisper gates
                            unexpected speech; raw latent is preserved.
    DETERMINISTIC_SILENT_DELIVERY — delivery audio is replaced with silence or
                            approved non-speech ambience; raw H3 artifact is
                            preserved separately for diagnosis.
    """

    H3_NATIVE_SPEECH = "H3_NATIVE_SPEECH"
    H3_SILENT_GENERATIVE = "H3_SILENT_GENERATIVE"
    DETERMINISTIC_SILENT_DELIVERY = "DETERMINISTIC_SILENT_DELIVERY"


class DialogueRealizationMode(StrEnum):
    """How the final delivery dialogue is produced.

    H3_NATIVE_GENERATIVE — PromptMaster text is the authoritative request;
                           H3 approximates it; Whisper performs post-render
                           adherence checking; word-perfect delivery is NOT
                           guaranteed.
    EXTERNAL_EXACT_AUDIO — a deterministic speech artifact is the authority;
                           delivery uses that approved artifact directly.
                           UNSUPPORTED until a validated local speech pipeline
                           is proven.
    """

    H3_NATIVE_GENERATIVE = "H3_NATIVE_GENERATIVE"
    EXTERNAL_EXACT_AUDIO = "EXTERNAL_EXACT_AUDIO"


class SilentSpeechClassification(StrEnum):
    """Classification of Whisper output for a SILENT Clip.

    Only RECOGNIZABLE_UNEXPECTED_SPEECH is BLOCKING.
    """

    NO_SPEECH = "NO_SPEECH"
    NON_SPEECH_VOCALIZATION = "NON_SPEECH_VOCALIZATION"
    AMBIENCE = "AMBIENCE"
    NOISE = "NOISE"
    WHISPER_LOW_CONFIDENCE = "WHISPER_LOW_CONFIDENCE"
    RECOGNIZABLE_UNEXPECTED_SPEECH = "RECOGNIZABLE_UNEXPECTED_SPEECH"


class DeliveryArtifactKind(StrEnum):
    """Identifies which artifact a stored path/SHA refers to."""

    RAW_H3_VIDEO = "RAW_H3_VIDEO"
    RAW_H3_AUDIO = "RAW_H3_AUDIO"
    RAW_H3_LATENT = "RAW_H3_LATENT"
    CONTINUATION_LATENT = "CONTINUATION_LATENT"
    DELIVERY_VIDEO = "DELIVERY_VIDEO"
    DELIVERY_AUDIO = "DELIVERY_AUDIO"
    THUMBNAIL_FIRST = "THUMBNAIL_FIRST"
    THUMBNAIL_25 = "THUMBNAIL_25"
    THUMBNAIL_50 = "THUMBNAIL_50"
    THUMBNAIL_75 = "THUMBNAIL_75"
    THUMBNAIL_FINAL = "THUMBNAIL_FINAL"


class StoryLedgerKind(StrEnum):
    """The kind of normalized story-state record."""

    CHARACTER_STATE = "CHARACTER_STATE"
    RELATIONSHIP_STATE = "RELATIONSHIP_STATE"
    PROP_STATE = "PROP_STATE"
    SCENE_TEMPORAL_STATE = "SCENE_TEMPORAL_STATE"


class DramaticUnitRole(StrEnum):
    """Immutable semantic role for one slot within a Beat schedule."""

    ESTABLISH = "ESTABLISH"
    DEVELOP = "DEVELOP"
    ESCALATE = "ESCALATE"
    TURN = "TURN"
    PAYOFF = "PAYOFF"
    EXIT = "EXIT"
    ESTABLISH_PAYOFF = "ESTABLISH_PAYOFF"
    BRIDGE = "BRIDGE"


class ProductionFailureCode(StrEnum):
    """Exhaustive durable failure classification for production stages."""

    LLM_START_FAILED = "LLM_START_FAILED"
    LLM_SCHEMA_INVALID = "LLM_SCHEMA_INVALID"
    LLM_QUALITY_GATE_FAILED = "LLM_QUALITY_GATE_FAILED"
    DIALOGUE_DURATION_OVER_BUDGET = "DIALOGUE_DURATION_OVER_BUDGET"
    DIALOGUE_REPLAN_REQUIRED = "DIALOGUE_REPLAN_REQUIRED"
    REFERENCE_AUTHORITY_FAILED = "REFERENCE_AUTHORITY_FAILED"
    VOICE_AUTHORITY_FAILED = "VOICE_AUTHORITY_FAILED"
    CANONICAL_SOURCE_MISMATCH = "CANONICAL_SOURCE_MISMATCH"
    RESOURCE_TRANSITION_FAILED = "RESOURCE_TRANSITION_FAILED"
    COMFYUI_SUBMIT_FAILED = "COMFYUI_SUBMIT_FAILED"
    RENDER_FAILED = "RENDER_FAILED"
    UNEXPECTED_SPEECH_DETECTED = "UNEXPECTED_SPEECH_DETECTED"
    DIALOGUE_TRUNCATED = "DIALOGUE_TRUNCATED"
    DIALOGUE_ADHERENCE_FAILED = "DIALOGUE_ADHERENCE_FAILED"
    H3_SPEECH_ADHERENCE_FAILURE = "H3_SPEECH_ADHERENCE_FAILURE"
    TEMPORAL_DRIFT = "TEMPORAL_DRIFT"
    VISUAL_CONTINUITY_WARNING = "VISUAL_CONTINUITY_WARNING"
    POST_RENDER_QC_FAILED = "POST_RENDER_QC_FAILED"
    # A validated ClipSpec failed deterministic H3 prompt compilation. Eligible
    # for one bounded, deterministic recompile -- never re-plan.
    H3_PROMPT_COMPILATION_FAILED = "H3_PROMPT_COMPILATION_FAILED"
    # SYSTEM_BLOCKED: the same validated ClipSpec failed prompt compilation
    # twice deterministically -- a prompt-compiler software defect, never
    # auto-retried.
    PROMPT_COMPILER_INVARIANT_FAILED = "PROMPT_COMPILER_INVARIANT_FAILED"
    # SYSTEM_BLOCKED: ReferenceAuthority/canonical-source contradiction (for
    # example ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY) -- never fabricate or
    # guess around infrastructure authority.
    REFERENCE_AUTHORITY_CONTRADICTION = "REFERENCE_AUTHORITY_CONTRADICTION"
    # SYSTEM_BLOCKED: the api graph about to be submitted to ComfyUI does not
    # match the requested prompt text/references (see
    # workflows/injector.py:_verify_effective_input) -- never submit a
    # mismatched prompt, never auto-retried.
    COMFYUI_PROMPT_PARITY_FAILED = "COMFYUI_PROMPT_PARITY_FAILED"

# Note: rejection reasons use the pre-existing ``ReviewReason`` enum above
# (already shared by Desktop and Discord via REVIEW_REASON_LABELS) rather
# than a second parallel vocabulary — see Section 12's "one entry point"
# principle applied to enums, not only to routes.
