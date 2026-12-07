"""LF2-R4T-F15-G -- product-safe silence derived-artifact policy.

apply_deterministic_silent_delivery() and apply_delivery_policy_if_needed()
already existed (F8 Section 5) and were already wired into the real approval
path (review_command_service.py's "approve" action). This file covers two
real gaps found while auditing that existing pipeline against the F15-G
repair brief:

1. The delivery-policy guard checked only ``dialogue_turns`` -- a Clip with
   an authored ``intentional_vocal_events`` entry (a laugh/gasp/sigh/grunt/
   mumble) but no dialogue_turns would still have its audio replaced,
   destroying an intentionally authored vocal event. Fixed to also exempt
   any Candidate carrying intentional_vocal_events.
2. Only the delivery/derived artifact's path+hash were persisted on
   Candidate.artifact_set_json -- the raw artifact's own path+hash (already
   computed) were discarded. Fixed to persist both, keeping RAW and
   PRODUCT/delivery evidence explicitly distinct.
"""

from __future__ import annotations

import subprocess
import types
import uuid
from pathlib import Path

from h3_studio.domain.enums import AudioOutputPolicy
from h3_studio.production.audio_policy import apply_deterministic_silent_delivery
from h3_studio.production.delivery_pipeline import apply_delivery_policy_if_needed


def _make_test_video(path: Path) -> None:
    """A tiny real video with an audible sine-wave tone, so a real ffmpeg
    audio-replace operation has something to actually replace."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def test_deterministic_silent_delivery_never_modifies_raw_artifact(tmp_path: Path) -> None:
    raw_video = tmp_path / "raw.mp4"
    _make_test_video(raw_video)
    raw_bytes_before = raw_video.read_bytes()

    result = apply_deterministic_silent_delivery(
        raw_video, tmp_path / "delivery", candidate_id=str(uuid.uuid4())
    )

    assert raw_video.read_bytes() == raw_bytes_before, "raw H3 artifact must never be modified"
    assert result.raw_video_path == str(raw_video)
    assert Path(result.delivery_video_path).is_file()
    assert result.delivery_video_path != result.raw_video_path
    assert result.delivery_video_sha256 != result.raw_video_sha256
    assert result.audio_policy == AudioOutputPolicy.DETERMINISTIC_SILENT_DELIVERY


def test_delivery_policy_exempts_candidate_with_intentional_vocal_event() -> None:
    """LF2-R4T-F15-G real bug: an authored vocal event with no dialogue_turns
    must NOT be blindly muted -- it is a speaker-bound vocal event, not
    silence. The guard is checked before any DB/file access, so a minimal
    stub with just the fields the guard reads is sufficient."""
    candidate = types.SimpleNamespace(
        clip_spec_json={"dialogue_turns": [], "intentional_vocal_events": ["Luca laughs softly."]},
        video_path="videos/candidates/clip_001/candidate_001.mp4",
    )
    result = apply_delivery_policy_if_needed(session=None, candidate=candidate, settings=None)
    assert result is None


def test_delivery_policy_exempts_speaking_candidate() -> None:
    candidate = types.SimpleNamespace(
        clip_spec_json={"dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Hi."}]},
        video_path="videos/candidates/clip_001/candidate_001.mp4",
    )
    result = apply_delivery_policy_if_needed(session=None, candidate=candidate, settings=None)
    assert result is None


def test_delivery_policy_exempts_candidate_with_no_video_path() -> None:
    candidate = types.SimpleNamespace(
        clip_spec_json={"dialogue_turns": [], "intentional_vocal_events": []},
        video_path=None,
    )
    result = apply_delivery_policy_if_needed(session=None, candidate=candidate, settings=None)
    assert result is None


def test_delivery_video_path_persisted_relative_to_output_root_and_promotable(
    tmp_path: Path,
) -> None:
    """Real regression for the Q5 near-miss: apply_deterministic_silent_delivery
    necessarily returns absolute filesystem paths (it writes real files), but
    canonical_storage.py's promotion path requires every persisted artifact
    path to be relative to the ComfyUI output root (matching
    candidate.video_path's own convention) -- storing the raw absolute
    delivery path made canonical promotion of ANY approved silent Candidate
    fail with "candidate artifact path must be safely relative to the
    ComfyUI output root". This was never caught before because no prior
    test exercised apply_delivery_policy_if_needed against a real
    CanonicalStorage/settings end to end."""
    from h3_studio.core.config import AppSettings
    from h3_studio.production.canonical_storage import CanonicalStorage

    output_root = tmp_path / "comfy_output"
    relative_video = "h3_studio/candidates/clip_999/candidate_001_00001_.mp4"
    raw_video_path = output_root / relative_video
    raw_video_path.parent.mkdir(parents=True)
    _make_test_video(raw_video_path)

    settings = AppSettings(comfyui_output_root=output_root)
    candidate = types.SimpleNamespace(
        id=uuid.uuid4(),
        clip_spec_json={"dialogue_turns": [], "intentional_vocal_events": []},
        video_path=relative_video,
        artifact_set_json=None,
        clip=types.SimpleNamespace(
            episode=types.SimpleNamespace(project=types.SimpleNamespace(settings_json={}))
        ),
    )

    stub_session = types.SimpleNamespace(add=lambda obj: None)
    result = apply_delivery_policy_if_needed(session=stub_session, candidate=candidate, settings=settings)

    assert result is not None
    delivery_video = candidate.artifact_set_json["delivery_video"]
    stored_path = delivery_video["path"]
    assert not Path(stored_path).is_absolute(), (
        f"delivery_video.path must be relative, got {stored_path!r}"
    )

    # Canonical promotion must actually be able to resolve it.
    storage = CanonicalStorage.from_settings(settings)
    resolved = storage.resolve_candidate_artifact(stored_path)
    assert resolved.is_file()
    assert resolved == (output_root / stored_path).resolve()
