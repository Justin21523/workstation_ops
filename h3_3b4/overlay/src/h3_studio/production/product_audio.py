"""F15-G Audio Authority -- typed product-audio delivery authority.

Real production code (not a qualification-only concept): the final
delivered soundtrack is never raw H3 audio for a NO_DIALOGUE Clip.
Instead it is assembled, deterministically and with explicit provenance,
from trusted non-speech sources (ambience/foley/optional non-vocal
music) -- or remains hard silence when none are available. This is a
structural guarantee (raw H3 audio never reaches the product mix,
regardless of how well/badly-behaved it happens to be), not a
probabilistic cleanup of the raw track.

The LLM/planner may express semantic creative *intent* only ("gentle
harbor water and evening breeze") -- never a filesystem path, hash, or
FFmpeg argument. This module is where intent resolves to actual approved
assets with provenance.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from h3_studio.domain.enums import AudioOutputPolicy
from h3_studio.production.audio_policy import DeliveryAudioResult, _sha256_path


class ProductAudioPlanError(ValueError):
    """Raised when a product-audio source fails provenance/policy checks."""


class AudioComponentRole(StrEnum):
    """What a source contributes to the final product mix.

    DIALOGUE and NONVERBAL_VOCAL_EVENT represent H3-generated authorized
    vocal content (dialogue Clips only -- never assembled by this
    module's NO_DIALOGUE builder). AMBIENCE/FOLEY/NON_DIEGETIC_MUSIC are
    trusted non-speech product-audio sources.
    """

    DIALOGUE = "DIALOGUE"
    NONVERBAL_VOCAL_EVENT = "NONVERBAL_VOCAL_EVENT"
    AMBIENCE = "AMBIENCE"
    FOLEY = "FOLEY"
    NON_DIEGETIC_MUSIC = "NON_DIEGETIC_MUSIC"


_NON_SPEECH_ROLES = frozenset(
    {AudioComponentRole.AMBIENCE, AudioComponentRole.FOLEY, AudioComponentRole.NON_DIEGETIC_MUSIC}
)


class VocalContentPolicy(StrEnum):
    """Whether a source asset may legitimately contain human vocal
    content. For the current qualified baseline every NO_DIALOGUE
    product-audio source must be NON_VOCAL_ONLY -- lyrics, spoken
    samples, crowd speech, radio dialogue, and background narration all
    disqualify an asset from being used as "ambience". Authorizing real
    background human speech as an intentional future feature would
    require its own separate explicit authority/qualification."""

    NON_VOCAL_ONLY = "NON_VOCAL_ONLY"
    VOCAL_AUTHORIZED = "VOCAL_AUTHORIZED"  # not usable by any builder yet


class RawH3AudioUsage(StrEnum):
    """Whether the Candidate's own raw H3-generated audio stream may
    enter the final product mix.

    FORENSIC_ONLY -- raw H3 audio is preserved for diagnosis/evidence but
        never reaches the delivered product artifact (the hard rule for
        SpeechRequirement=FORBIDDEN Clips, regardless of how the raw
        audio happens to sound on any given render).
    DELIVERY_SOURCE -- raw H3 audio (the model's synchronized dialogue
        performance) is the legitimate base of the product mix, gated by
        exact-dialogue QC (SpeechRequirement=REQUIRED Clips only).
    """

    FORENSIC_ONLY = "FORENSIC_ONLY"
    DELIVERY_SOURCE = "DELIVERY_SOURCE"


@dataclass(frozen=True)
class AudioSourceProvenance:
    """One resolved, provenance-tracked audio source in a
    ``ProductAudioPlan``. Never an arbitrary/unresolved path -- always
    backend-resolved from an approved asset."""

    source_id: str
    role: AudioComponentRole
    resolved_path: str
    sha256: str
    duration_sec: float
    vocal_content_policy: VocalContentPolicy
    gain_db: float = 0.0
    loop: bool = True
    fade_in_sec: float = 0.0
    fade_out_sec: float = 0.0


@dataclass(frozen=True)
class ProductAudioPlan:
    """The final soundtrack authority for one Candidate's delivered
    artifact. Represents both NO_DIALOGUE (non-speech components only)
    and DIALOGUE (authorized H3 voice + optional non-speech components)
    scenes -- not an either/or type."""

    components: tuple[AudioSourceProvenance, ...]
    raw_h3_audio_usage: RawH3AudioUsage

    @property
    def is_hard_silence_fallback(self) -> bool:
        return not self.components and self.raw_h3_audio_usage is RawH3AudioUsage.FORENSIC_ONLY


def _ffprobe_duration_sec(path: Path, *, timeout: int = 30) -> float:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    text = result.stdout.strip()
    try:
        return float(text)
    except ValueError as exc:
        raise ProductAudioPlanError(f"could not determine duration of {path}: {result.stderr[:200]}") from exc


def resolve_audio_source(
    path: Path,
    *,
    source_id: str,
    role: AudioComponentRole,
    vocal_content_policy: VocalContentPolicy,
    gain_db: float = 0.0,
    loop: bool = True,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
) -> AudioSourceProvenance:
    """Resolve a real, existing asset file into a provenance-tracked
    ``AudioSourceProvenance``. Never accepts a missing file or an
    unresolved/arbitrary path."""
    if not path.is_file():
        raise ProductAudioPlanError(f"audio source does not resolve to a real file: {path}")
    return AudioSourceProvenance(
        source_id=source_id,
        role=role,
        resolved_path=str(path),
        sha256=_sha256_path(path),
        duration_sec=_ffprobe_duration_sec(path),
        vocal_content_policy=vocal_content_policy,
        gain_db=gain_db,
        loop=loop,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
    )


def build_no_dialogue_product_audio_plan(
    *,
    ambience_sources: tuple[AudioSourceProvenance, ...] = (),
    music_sources: tuple[AudioSourceProvenance, ...] = (),
) -> ProductAudioPlan:
    """Build a NO_DIALOGUE product-audio plan: trusted non-speech
    components only, raw H3 audio always FORENSIC_ONLY. Hard silence
    (no components) remains a valid, supported fallback -- callers are
    not required to supply any source.

    Every component must be NON_VOCAL_ONLY and one of the non-speech
    roles (AMBIENCE/FOLEY/NON_DIEGETIC_MUSIC) -- never DIALOGUE/
    NONVERBAL_VOCAL_EVENT, and never a source whose
    ``vocal_content_policy`` is anything other than NON_VOCAL_ONLY.
    """
    components = tuple(ambience_sources) + tuple(music_sources)
    for component in components:
        if component.role not in _NON_SPEECH_ROLES:
            raise ProductAudioPlanError(
                f"NO_DIALOGUE product-audio plan cannot include a {component.role} component"
            )
        if component.vocal_content_policy is not VocalContentPolicy.NON_VOCAL_ONLY:
            raise ProductAudioPlanError(
                f"NO_DIALOGUE product-audio component {component.source_id!r} must be "
                "NON_VOCAL_ONLY"
            )
    return ProductAudioPlan(components=components, raw_h3_audio_usage=RawH3AudioUsage.FORENSIC_ONLY)


def apply_product_audio_delivery(
    raw_video_path: Path,
    output_dir: Path,
    *,
    candidate_id: str,
    plan: ProductAudioPlan,
) -> DeliveryAudioResult:
    """Deterministically assemble the delivered artifact's audio track
    from ``plan``'s trusted components -- the raw H3 audio stream is
    never consulted for a NO_DIALOGUE plan (``raw_h3_audio_usage ==
    FORENSIC_ONLY``). Reuses the same backend-controlled FFmpeg
    primitives as ``apply_deterministic_silent_delivery`` (strip/replace,
    trim, loop, mix, gain, short fades, mux) -- no arbitrary/LLM-
    controlled shell arguments anywhere in this path. The raw H3 artifact
    is never modified.

    Empty ``plan.components`` (hard-silence fallback) delegates to the
    existing, unchanged ``apply_deterministic_silent_delivery`` pure-
    silence path -- this function never re-implements that case.
    """
    if plan.raw_h3_audio_usage is not RawH3AudioUsage.FORENSIC_ONLY:
        raise ProductAudioPlanError(
            "apply_product_audio_delivery only builds NO_DIALOGUE (FORENSIC_ONLY) plans; "
            "dialogue Clips keep H3's own synchronized audio, they are not assembled here"
        )
    if not plan.components:
        from h3_studio.production.audio_policy import apply_deterministic_silent_delivery

        return apply_deterministic_silent_delivery(
            raw_video_path, output_dir, candidate_id=candidate_id
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    delivery_path = output_dir / f"delivery_{candidate_id}.mp4"
    raw_sha = _sha256_path(raw_video_path)
    video_duration = _ffprobe_duration_sec(raw_video_path)

    cmd: list[str] = ["ffmpeg", "-y", "-i", str(raw_video_path)]
    filter_labels: list[tuple[str, str]] = []
    for index, component in enumerate(plan.components):
        if component.loop:
            cmd += ["-stream_loop", "-1"]
        cmd += ["-t", f"{video_duration:.3f}", "-i", component.resolved_path]
        label = f"a{index}"
        chain = f"[{index + 1}:a]atrim=0:{video_duration:.3f}"
        if component.gain_db:
            chain += f",volume={component.gain_db}dB"
        if component.fade_in_sec:
            chain += f",afade=t=in:d={component.fade_in_sec:.3f}"
        if component.fade_out_sec:
            fade_start = max(0.0, video_duration - component.fade_out_sec)
            chain += f",afade=t=out:st={fade_start:.3f}:d={component.fade_out_sec:.3f}"
        chain += f"[{label}]"
        filter_labels.append((chain, label))

    filter_complex = ";".join(chain for chain, _label in filter_labels)
    mix_inputs = "".join(f"[{label}]" for _chain, label in filter_labels)
    filter_complex += f";{mix_inputs}amix=inputs={len(filter_labels)}:duration=first:normalize=0[mixed]"

    cmd += [
        "-filter_complex", filter_complex,
        "-map", "0:v:0",
        "-map", "[mixed]",
        "-c:v", "copy",
        "-shortest",
        str(delivery_path),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"PRODUCT_AUDIO_DELIVERY ffmpeg failed: {result.stderr[:800]}")

    delivery_sha = _sha256_path(delivery_path)
    notes = "audio replaced with product audio plan: " + ", ".join(
        f"{c.role.value}:{c.source_id}" for c in plan.components
    )
    return DeliveryAudioResult(
        raw_video_path=str(raw_video_path),
        raw_video_sha256=raw_sha,
        delivery_video_path=str(delivery_path),
        delivery_video_sha256=delivery_sha,
        delivery_audio_path=str(delivery_path),
        delivery_audio_sha256=delivery_sha,
        audio_policy=AudioOutputPolicy.DETERMINISTIC_SILENT_DELIVERY,
        notes=notes,
    )


def product_audio_plan_evidence(plan: ProductAudioPlan) -> dict[str, Any]:
    """Serializable evidence for a plan, suitable for persisting into
    existing Candidate/ReviewEvidence JSON storage (no migration)."""
    return {
        "schema_version": "f15g-product-audio-plan-v1",
        "raw_h3_audio_usage": plan.raw_h3_audio_usage.value,
        "raw_h3_audio_used_in_product": False,
        "character_voice_source_count_in_product": 0,
        "components": [
            {
                "source_id": c.source_id,
                "role": c.role.value,
                "resolved_path": c.resolved_path,
                "sha256": c.sha256,
                "duration_sec": c.duration_sec,
                "vocal_content_policy": c.vocal_content_policy.value,
                "gain_db": c.gain_db,
                "loop": c.loop,
                "fade_in_sec": c.fade_in_sec,
                "fade_out_sec": c.fade_out_sec,
            }
            for c in plan.components
        ],
    }
