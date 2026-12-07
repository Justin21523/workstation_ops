from __future__ import annotations

import argparse
import base64
import importlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import types
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from h3_studio.qc.contracts import AdapterResult, QCInferenceRequest


def cosine_similarity(vector_a: Sequence[float], vector_b: Sequence[float]) -> float:
    """Batch L2.6A: a single, pure-Python (no numpy/torch dependency),
    independently unit-tested cosine similarity implementation shared by
    every embedding-comparison adapter.

    Normalizes internally from the raw vectors -- callers must NOT
    pre-normalize either input before calling this (that was exactly the
    class of bug found in Batch L2.5: one side normalized, the other left
    raw). Returns 0.0 for a degenerate (near-zero-length) vector rather
    than dividing by ~0.
    """
    if len(vector_a) != len(vector_b):
        raise ValueError(f"vector length mismatch: {len(vector_a)} vs {len(vector_b)}")
    dot = sum(a * b for a, b in zip(vector_a, vector_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vector_a))
    norm_b = math.sqrt(sum(b * b for b in vector_b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    return dot / (norm_a * norm_b)


def parse_syncnet_offset_confidence_log(log_text: str) -> dict[str, list[int] | list[float]]:
    """Batch L2.6B-R3 Sections 10-11 -- pure, numpy/torch-free extraction
    of SyncNetInstance.evaluate()'s per-track AV offset (frames) and
    confidence (median-vs-minimum distance gap) from the SAME existing
    ``run_syncnet.py`` subprocess's stdout/stderr log text.

    ``run_syncnet.py`` only ever pickles the raw per-track distance
    arrays to ``activesd.pckl`` -- offset/confidence are computed inside
    ``SyncNetInstance.evaluate()`` but only ever reach its own
    ``logger.info`` calls (``"AV offset: \\t%d"``, ``"Confidence: \\t%.3f"``),
    never a file. This is additive evidence extraction from an unmodified
    external tool's own diagnostic output -- no second model, no
    redesign of the existing SyncNet integration.
    """
    return {
        "av_offsets": [int(v) for v in re.findall(r"AV offset:\s*(-?\d+)", log_text)],
        "confidences": [float(v) for v in re.findall(r"Confidence:\s*(-?[\d.]+)", log_text)],
    }


def distinct_expected_speaker_keys(expected_speakers: Sequence[str]) -> set[str]:
    """``request.expected_speakers`` (qc/worker.py) carries one entry per
    dialogue turn, not deduplicated. Callers that need to know how many
    distinct speakers a Clip expects must go through this, not re-derive
    it ad hoc."""
    return {key for key in expected_speakers if key}


def resolve_best_matching_face(
    faces: Sequence[Any], reference_embeddings: Sequence[Sequence[float]], *, min_det_score: float = 0.45
) -> tuple[float | None, dict[str, Any] | None]:
    """Batch L2.6B-R1 Sections 3-4 -- the ONE shared face-identity
    comparison authority, used by both ``_run_face_identity`` and
    ``_run_speaker_mouth_probe`` so no two subtly different
    character-recognition algorithms exist (``DUPLICATE_FACE_IDENTITY_
    ALGORITHM = FALSE``).

    Root cause this fixes (proven, not assumed): the pre-remediation code
    in both callers took only ``faces[0]`` per sampled frame -- whichever
    face InsightFace's detector happened to return first. On a real
    two-character Candidate (confirmed via
    ``ClipSpec.present_subject_keys == ["s1", "s2"]`` for the exact
    fixture that exposed this), ``faces[0]`` is not guaranteed to be the
    same physical person from one sampled frame to the next. The
    Batch L2.6B mouth-probe's real wrong-reference-outranks-correct-
    reference finding is explained exactly by this: for several of its 8
    narrow-window sampled frames, ``faces[0]`` was very plausibly
    Alberto's face, not Luca's -- scoring that face against Alberto's own
    reference then legitimately won, while scoring the SAME (wrong,
    Alberto) face against Luca's reference legitimately lost. This
    function instead scans EVERY face detected in the frame and returns
    whichever one best matches the reference embeddings actually being
    checked -- so a second visible character can never contaminate this
    character's own measurement.

    Also applies a minimum detector-confidence quality gate (Section 6) --
    a low-confidence detection is excluded before scoring rather than
    allowed to inject a low-quality observation into the result.
    """
    np = importlib.import_module("numpy")
    best_score: float | None = None
    best_quality: dict[str, Any] | None = None
    for face in faces:
        det_score = float(getattr(face, "det_score", 1.0))
        bbox = getattr(face, "bbox", None)
        if bbox is None or det_score < min_det_score:
            continue
        area = max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))
        embedding = np.asarray(face.embedding, dtype=np.float32).tolist()
        similarity = max(cosine_similarity(reference, embedding) for reference in reference_embeddings)
        if best_score is None or similarity > best_score:
            best_score = similarity
            best_quality = {"det_score": det_score, "bbox_area": area, "bbox": [float(v) for v in bbox]}
    return best_score, best_quality


def resolve_face_identity_per_character(
    faces: Sequence[Any], references_by_character: dict[str, list[list[float]]], *, min_det_score: float = 0.45
) -> dict[str, tuple[float | None, dict[str, Any] | None]]:
    """Batch L2.6B-R1 -- COMPETITIVE (mutual, greedy-bipartite) per-frame
    face-to-character assignment. This is the actual, proven fix for the
    real wrong-reference inversion (Section 3): querying each character
    independently via ``resolve_best_matching_face(faces, this_characters
    _refs)`` -- i.e. "which face best matches THIS reference" -- lets a
    real, strong DISTRACTOR face (a second visible character with better
    pose/lighting) win a character's query even when that character's own
    true (but lower-quality-posed) face is also present and detected.

    Proven on the exact real fixture that exposed this
    (``c041e9a7...``, a genuine two-character composition, confirmed
    frame-by-frame): per-face similarity to BOTH references shows the
    left-side face (Luca, partially turned away, det_score 0.51-0.79)
    scores higher against Luca's own reference than against Alberto's in
    8/8 sampled frames, and the right-side face (Alberto, frontal,
    det_score 0.62-0.87) scores higher against Alberto's own reference
    in 8/8 frames -- per-face disambiguation is unambiguous and correct.
    The prior per-character-independent-query approach broke this by
    letting Alberto's stronger, better-posed face occasionally outscore
    Luca's own (correctly detected, just lower-quality-posed) face on a
    query FOR Luca's reference specifically (frame 3: Alberto's face
    scores 0.495 vs Luca's reference, higher than Luca's own face's 0.427
    against his own reference).

    Algorithm: score every (face, character) pair, sort descending, then
    greedily assign highest-scoring pairs first, skipping any pair whose
    face or character has already been claimed -- a face already spoken
    for cannot be reassigned to a second character's query, and a
    character already matched does not keep competing for a second face.
    This is a standard greedy approximation of bipartite (Hungarian)
    matching, sufficient for the small (2-4 face, 2-4 character) case QC
    evidence needs here.
    """
    np = importlib.import_module("numpy")
    quality_faces: list[tuple[int, Any, float, dict[str, Any]]] = []
    for index, face in enumerate(faces):
        det_score = float(getattr(face, "det_score", 1.0))
        bbox = getattr(face, "bbox", None)
        if bbox is None or det_score < min_det_score:
            continue
        area = max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))
        embedding = np.asarray(face.embedding, dtype=np.float32).tolist()
        quality = {"det_score": det_score, "bbox_area": area, "bbox": [float(v) for v in bbox]}
        quality_faces.append((index, embedding, det_score, quality))

    candidates: list[tuple[int, str, float, dict[str, Any]]] = []
    for face_index, embedding, _det_score, quality in quality_faces:
        for character, refs in references_by_character.items():
            if not refs:
                continue
            score = max(cosine_similarity(reference, embedding) for reference in refs)
            candidates.append((face_index, character, score, quality))
    return greedy_bipartite_face_assignment(candidates, character_keys=list(references_by_character))


def greedy_bipartite_face_assignment(
    candidates: Sequence[tuple[int, str, float, dict[str, Any]]], *, character_keys: Sequence[str]
) -> dict[str, tuple[float | None, dict[str, Any] | None]]:
    """Pure, numpy-free assignment logic extracted from
    ``resolve_face_identity_per_character`` so the actual competitive
    (greedy-bipartite) algorithm is independently unit-testable without
    the ML conda env. ``candidates`` is a flat list of
    ``(face_index, character, score, quality)`` tuples (every face x every
    character pairing that passed the quality gate); this function only
    does the assignment, never the embedding/scoring."""
    ordered = sorted(candidates, key=lambda item: item[2], reverse=True)
    result: dict[str, tuple[float | None, dict[str, Any] | None]] = {
        character: (None, None) for character in character_keys
    }
    claimed_faces: set[int] = set()
    claimed_characters: set[str] = set()
    for face_index, character, score, quality in ordered:
        if face_index in claimed_faces or character in claimed_characters:
            continue
        result[character] = (score, quality)
        claimed_faces.add(face_index)
        claimed_characters.add(character)
    return result


def is_single_speaker_clip(expected_speakers: Sequence[str]) -> bool:
    """Batch L2.6A Section 7: true only when a Clip's own dialogue
    authority names at most one distinct speaker. A whole-clip audio
    embedding is only a clean single-speaker comparison when this is
    True -- callers must never treat a multi-speaker clip's whole-clip
    embedding as equivalent to an isolated single-speaker segment."""
    return len(distinct_expected_speaker_keys(expected_speakers)) <= 1


def _unavailable(adapter_id: str, reason: str) -> AdapterResult:
    return AdapterResult(
        adapter_id=adapter_id,
        adapter_version="1.0",
        status="UNAVAILABLE",
        error=reason,
    )


def _require_file(adapter_id: str, path: str | None, label: str) -> Path | AdapterResult:
    if not path:
        return _unavailable(adapter_id, f"{label} is not configured")
    candidate = Path(path).expanduser().resolve()
    if not candidate.is_file() or candidate.stat().st_size <= 0:
        return _unavailable(adapter_id, f"{label} is missing or empty")
    return candidate


def _insightface_root(model: Path) -> str:
    """Return the directory InsightFace expects as its model root.

    The registry stores individual ONNX files, while FaceAnalysis discovers a
    model pack below ``<root>/models/<pack>``.  Supporting both the standard
    layout and a direct pack path keeps load tests honest.
    """
    for parent in (model, *model.parents):
        if parent.name == "models":
            return parent.parent.as_posix()
    return model.parent.parent.as_posix()


def _run_whisper(request: QCInferenceRequest) -> AdapterResult:
    model = _require_file(request.adapter_id, request.model_path, "Whisper model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    # Batch L2.6B-R2 Section 5-6: an optional turn window lets this SAME
    # Whisper authority (Section 8: no second ASR runtime) transcribe just
    # the sample-accurate extracted turn audio, so its transcript can be
    # compared against the expected DialogueEvent text as a genuine
    # content-verification gate -- never assuming timestamps alone prove
    # the correct audio was extracted.
    window_start = request.payload.get("window_start")
    window_end = request.payload.get("window_end")
    transcribe_target = video
    try:
        if window_start is not None or window_end is not None:
            with tempfile.TemporaryDirectory(prefix="h3-whisper-window-") as temp:
                sliced = extract_audio_window_wav(
                    video, Path(temp), start=window_start, end=window_end, label="whisper_window"
                )
                if isinstance(sliced, AdapterResult):
                    return sliced
                return _transcribe_with_whisper(request, model, sliced)
        return _transcribe_with_whisper(request, model, transcribe_target)
    except Exception as exc:
        return _unavailable(request.adapter_id, f"Whisper load/inference failed: {exc}")


def _transcribe_with_whisper(request: QCInferenceRequest, model: Path, audio_path: Path) -> AdapterResult:
    try:
        import whisper  # type: ignore[import-not-found]

        loaded = whisper.load_model(str(model), device="cpu")
        result = loaded.transcribe(str(audio_path), word_timestamps=True, fp16=False)
        # F9 Section 9: openai-whisper already returns no_speech_prob and
        # avg_logprob per segment; extracting them costs nothing extra and
        # lets the silent-speech classifier distinguish real speech from an
        # ASR hallucination over noise instead of trusting transcript text
        # alone.
        segments = [
            {
                "start": float(item["start"]),
                "end": float(item["end"]),
                "text": str(item["text"]).strip(),
                "no_speech_prob": float(item["no_speech_prob"])
                if item.get("no_speech_prob") is not None
                else None,
                "avg_logprob": float(item["avg_logprob"])
                if item.get("avg_logprob") is not None
                else None,
                # Batch L2.6B-R2 Section 7-8: openai-whisper already computes
                # word-level timestamps when word_timestamps=True (requested
                # above since L1) but this codebase previously discarded them,
                # leaving only segment-granularity alignment -- too coarse for
                # 0.5-2.0s alternating H3 turns where one segment can span
                # more than one expected speaker turn. Exposing them here is
                # purely additive evidence (no schema change, no second ASR
                # runtime) so turn alignment can use word-level boundaries
                # when a segment spans multiple turns.
                "words": [
                    {
                        "word": str(word.get("word", "")).strip(),
                        "start": float(word["start"]) if word.get("start") is not None else None,
                        "end": float(word["end"]) if word.get("end") is not None else None,
                        "probability": float(word["probability"])
                        if word.get("probability") is not None
                        else None,
                    }
                    for word in item.get("words", []) or []
                ],
            }
            for item in result.get("segments", [])
        ]
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="1.1-windowed-word-timestamps",
            status="PASS" if segments else "REVIEW_REQUIRED",
            score=100.0 if segments else 0.0,
            metrics={"segment_count": len(segments), "language": result.get("language")},
            evidence={
                "segments": segments,
                "observed_transcript": " ".join(str(item["text"]) for item in segments),
            },
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"Whisper load/inference failed: {exc}")


def _run_face_identity(request: QCInferenceRequest) -> AdapterResult:
    model = _require_file(request.adapter_id, request.model_path, "face model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    if not request.reference_paths:
        return _unavailable(request.adapter_id, "locked character references are not configured")
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
        from insightface.app import FaceAnalysis  # type: ignore[import-not-found]

        app = FaceAnalysis(name="buffalo_l", root=_insightface_root(model))
        app.prepare(ctx_id=-1, det_size=(640, 640))
        references: list[Any] = []
        for reference_path in request.reference_paths:
            image = cv2.imread(str(Path(reference_path).expanduser().resolve()))
            if image is None:
                continue
            faces = app.get(image)
            if faces:
                # Batch L2.6A: raw embedding, unnormalized -- cosine_similarity()
                # normalizes both sides internally exactly once. Batch L2.5
                # found a bug here from manual normalization done on only
                # one side of a hand-rolled dot product; the shared,
                # independently unit-tested helper removes that whole bug
                # class rather than re-auditing hand-rolled math per adapter.
                references.append(np.asarray(faces[0].embedding, dtype=np.float32).tolist())
        if not references:
            return _unavailable(request.adapter_id, "no face could be extracted from references")
        capture = cv2.VideoCapture(str(video))
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        sample_count = min(12, max(1, frame_count))
        scores: list[float] = []
        low_quality_frames = 0
        for index in range(sample_count):
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(index * frame_count / sample_count))
            ok, image = capture.read()
            if not ok:
                continue
            faces = app.get(image)
            if not faces:
                continue
            # Batch L2.6B-R1: scan every detected face, not just faces[0]
            # -- see resolve_best_matching_face's docstring for the real,
            # proven root cause this fixes on multi-character frames.
            similarity, _quality = resolve_best_matching_face(faces, references)
            if similarity is None:
                low_quality_frames += 1
                continue
            scores.append(similarity)
        capture.release()
        if not scores:
            return AdapterResult(
                adapter_id=request.adapter_id,
                adapter_version="1.1-shared-face-authority",
                status="REVIEW_REQUIRED",
                score=0.0,
                metrics={"sampled_frames": sample_count, "face_frames": 0, "low_quality_frames": low_quality_frames},
                evidence={"reason": "no face detected in sampled frames"},
            )
        score = max(0.0, min(100.0, sum(scores) / len(scores) * 100.0))
        status = "PASS" if score >= 55.0 else "FAIL"
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="1.1-shared-face-authority",
            status=status,
            score=round(score, 2),
            metrics={
                "sampled_frames": sample_count,
                "face_frames": len(scores),
                "low_quality_frames": low_quality_frames,
                "mean_similarity": score / 100.0,
            },
            evidence={"similarities": [round(value, 4) for value in scores]},
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"InsightFace load/inference failed: {exc}")


def _run_speaker_mouth_probe(request: QCInferenceRequest) -> AdapterResult:
    """Batch L2.6B Sections 10-14, remediated in L2.6B-R1 -- per-character
    face-track sampling fused with a DETERMINISTIC mouth-motion PROXY over
    a caller-supplied time window
    (``request.payload["window_start"/"window_end"]``).

    Honesty (module-level discipline shared with post_render_quality.py's
    PROXY-vs-REAL_MODEL tagging): this is NOT a calibrated SyncNet
    per-character identity claim. Real SyncNet evidence
    (``_run_lip_sync``) must be consulted as supporting evidence
    alongside this, never replaced by it.

    Batch L2.6B-R1 fix (Sections 3-4): this now goes through the SAME
    shared face-identity authority ``resolve_best_matching_face``/
    ``resolve_face_identity_per_character`` that ``_run_face_identity``
    uses -- it no longer blindly reads ``faces[0]`` per sampled frame
    (the proven root cause of L2.6B's wrong-reference-outranks-correct
    finding on a real two-character frame), and the mouth-region crop is
    now taken from the WINNING face's own bounding box, never an
    arbitrary "first detected" face that might belong to a different
    character. ``request.payload["other_character_reference_paths"]``
    (optional, ``dict[str, list[str]]``) enables genuine N-way reference
    competition per sampled frame (Section 7) -- the primary
    ``request.reference_paths`` is always scored under the key
    ``"__primary__"``.
    """
    model = _require_file(request.adapter_id, request.model_path, "face model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    if not request.reference_paths:
        return _unavailable(request.adapter_id, "no character reference image supplied")
    window_start = request.payload.get("window_start")
    window_end = request.payload.get("window_end")
    if window_start is None or window_end is None or float(window_end) <= float(window_start):
        return _unavailable(request.adapter_id, "a valid window_start/window_end must be supplied")
    sample_count = int(request.payload.get("sample_count", 8))
    other_reference_paths: dict[str, list[str]] = request.payload.get("other_character_reference_paths") or {}
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
        from insightface.app import FaceAnalysis

        app = FaceAnalysis(name="buffalo_l", root=_insightface_root(model))
        app.prepare(ctx_id=-1, det_size=(640, 640))

        def _embed_references(paths: list[str]) -> list[list[float]]:
            embeddings: list[list[float]] = []
            for reference_path in paths:
                image = cv2.imread(str(Path(reference_path).expanduser().resolve()))
                if image is None:
                    continue
                ref_faces = app.get(image)
                if ref_faces:
                    embeddings.append(np.asarray(ref_faces[0].embedding, dtype=np.float32).tolist())
            return embeddings

        references_by_character: dict[str, list[list[float]]] = {"__primary__": _embed_references(list(request.reference_paths))}
        for character, paths in other_reference_paths.items():
            references_by_character[character] = _embed_references(paths)
        if not references_by_character.get("__primary__"):
            return _unavailable(request.adapter_id, "no face could be extracted from the character reference")

        capture = cv2.VideoCapture(str(video))
        fps = capture.get(cv2.CAP_PROP_FPS) or 0.0
        if fps <= 0:
            capture.release()
            return _unavailable(request.adapter_id, "video reports no usable frame rate")

        frame_width = capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0.0
        frame_height = capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0.0
        similarities: list[float | None] = []
        competition_by_frame: list[dict[str, float | None]] = []
        # Batch L2.6C Section 9: coarse, NORMALIZED bbox center/scale for
        # the winning "__primary__" face -- additive evidence reusing the
        # bbox already computed for the mouth crop above, never a second
        # detection pass. Never claims pixel-exact position; only a
        # coarse [0,1]-normalized proxy for cross-clip spatial continuity.
        bbox_by_frame: list[dict[str, float] | None] = []
        low_quality_frames = 0
        mouth_crops: list[Any | None] = []
        for index in range(sample_count):
            timestamp = float(window_start) + (float(window_end) - float(window_start)) * index / max(1, sample_count - 1)
            # Frame-index seeking is more precise than CAP_PROP_POS_MSEC
            # for short windows near a container's early keyframes.
            capture.set(cv2.CAP_PROP_POS_FRAMES, round(timestamp * fps))
            ok, frame = capture.read()
            if not ok:
                similarities.append(None)
                competition_by_frame.append({})
                mouth_crops.append(None)
                bbox_by_frame.append(None)
                continue
            faces = app.get(frame)
            if not faces:
                similarities.append(None)
                competition_by_frame.append({})
                mouth_crops.append(None)
                bbox_by_frame.append(None)
                continue
            per_character = resolve_face_identity_per_character(faces, references_by_character)
            frame_scores = {character: result[0] for character, result in per_character.items()}
            competition_by_frame.append(frame_scores)
            primary_score, primary_quality = per_character.get("__primary__", (None, None))
            if primary_score is None or primary_quality is None:
                low_quality_frames += 1
                similarities.append(None)
                mouth_crops.append(None)
                bbox_by_frame.append(None)
                continue
            similarities.append(primary_score)
            x1, y1, x2, y2 = (int(v) for v in primary_quality["bbox"])
            if frame_width > 0 and frame_height > 0:
                bbox_by_frame.append({
                    "normalized_center_x": ((x1 + x2) / 2.0) / frame_width,
                    "normalized_center_y": ((y1 + y2) / 2.0) / frame_height,
                    "relative_scale": primary_quality["bbox_area"] / (frame_width * frame_height),
                })
            else:
                bbox_by_frame.append(None)
            height = max(1, y2 - y1)
            width = max(1, x2 - x1)
            mouth_top = y1 + int(height * 0.6)
            mouth_bottom = y1 + int(height * 1.0)
            mouth_left = x1 + int(width * 0.2)
            mouth_right = x1 + int(width * 0.8)
            crop = frame[max(0, mouth_top):mouth_bottom, max(0, mouth_left):mouth_right]
            if crop.size == 0:
                mouth_crops.append(None)
                continue
            mouth_crops.append(cv2.cvtColor(cv2.resize(crop, (48, 32)), cv2.COLOR_BGR2GRAY))
        capture.release()

        motion_energy: list[float | None] = [None]
        for previous, current in itertools.pairwise(mouth_crops):
            if previous is None or current is None:
                motion_energy.append(None)
            else:
                motion_energy.append(float(np.mean(cv2.absdiff(previous, current))))

        usable = [value for value in similarities if value is not None]
        median_similarity = float(np.median(usable)) if usable else None
        coverage = len(usable) / sample_count if sample_count else 0.0

        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="2.1-shared-face-authority-with-bbox",
            status="REVIEW_REQUIRED",
            score=None,
            metrics={
                "sampled_frames": sample_count,
                "fps": fps,
                "usable_frames": len(usable),
                "low_quality_frames": low_quality_frames,
                "coverage_ratio": round(coverage, 4),
                "median_similarity": round(median_similarity, 4) if median_similarity is not None else None,
            },
            evidence={
                "engine": "InsightFace-shared-authority + OpenCV-motion-proxy",
                "similarities": similarities,
                "competition_by_frame": competition_by_frame,
                "motion_energy": motion_energy,
                "bbox_by_frame": bbox_by_frame,
                "method": "DETERMINISTIC_PROXY",
            },
            error="mouth-motion evidence is a deterministic proxy, not calibrated lip-sync identity",
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"speaker-mouth probe failed: {exc}")


_RAFT_SOURCE_ROOT = "/mnt/c/ai_models/vision/flow/RAFT"


def _sample_video_frames(video_path: str, positions: tuple[float, ...]) -> list[Any] | AdapterResult:
    """Read frames at the given fractional positions (0.0-1.0) of the video,
    matching the same 0/25/50/75/100% convention used by the
    continuity_frames extracted at render time."""
    cv2 = importlib.import_module("cv2")
    capture = cv2.VideoCapture(video_path)
    try:
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if frame_count <= 1:
            return _unavailable("visual_continuity", "video has insufficient frames")
        frames = []
        for position in positions:
            index = min(frame_count - 1, max(0, round(position * (frame_count - 1))))
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            if not ok:
                return _unavailable("visual_continuity", f"could not read frame at position {position}")
            frames.append(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        return frames
    finally:
        capture.release()


def _run_raft_optical_flow(request: QCInferenceRequest) -> AdapterResult:
    """Real RAFT (small variant) optical-flow evidence across the same
    0/25/50/75/100% intra-Clip frame positions as the extracted
    continuity_frames -- catches a mid-Clip discontinuity (e.g. a scene/
    character break) that boundary-only checks miss.

    Smoke-tested against real live-run evidence this session: a known-bad
    Candidate with a real mid-Clip scene break showed a 175.0 mean flow
    magnitude at the exact break transition, against a 6-60 range everywhere
    else (including a full known-good Candidate) -- a clean, large
    separation. Still returned as WARNING/diagnostic (not BLOCKING) until a
    broader calibration set confirms the threshold; see
    production/content_profile.py's evaluator-honesty PROXY-vs-REAL_MODEL
    distinction (this adapter is genuine model inference, unlike the old
    OpenCV frame-difference proxy it replaces for visual_continuity)."""
    model = _require_file(request.adapter_id, request.model_path, "RAFT checkpoint")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    try:
        frames_or_error = _sample_video_frames(str(video), (0.0, 0.25, 0.5, 0.75, 1.0))
        if isinstance(frames_or_error, AdapterResult):
            return frames_or_error
        frames = frames_or_error

        sys.path.insert(0, f"{_RAFT_SOURCE_ROOT}/core")
        try:
            torch = importlib.import_module("torch")
            raft_module = importlib.import_module("raft")
        finally:
            sys.path.remove(f"{_RAFT_SOURCE_ROOT}/core")

        # RAFT's own model code does `'dropout' not in self.args`, which
        # requires argparse.Namespace's __contains__ -- SimpleNamespace does
        # not support `in` at all and raises TypeError.
        args = argparse.Namespace(
            small=True, mixed_precision=False, dropout=0, alternate_corr=False
        )
        raft_model = raft_module.RAFT(args)
        state_dict = torch.load(str(model), map_location="cpu")
        state_dict = {
            (key[len("module.") :] if key.startswith("module.") else key): value
            for key, value in state_dict.items()
        }
        raft_model.load_state_dict(state_dict)
        raft_model.eval()

        def to_tensor(frame: Any) -> Any:
            return torch.from_numpy(frame).permute(2, 0, 1).float()[None]

        labels = ("0%->25%", "25%->50%", "50%->75%", "75%->100%")
        pair_means: list[float] = []
        pair_max: list[float] = []
        with torch.no_grad():
            for previous, current in itertools.pairwise(frames):
                _, flow_up = raft_model(
                    to_tensor(previous), to_tensor(current), iters=12, test_mode=True
                )
                magnitude = torch.sqrt((flow_up**2).sum(dim=1))
                pair_means.append(round(float(magnitude.mean()), 4))
                pair_max.append(round(float(magnitude.max()), 4))

        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="raft-small-1.0",
            status="PASS_WITH_WARNING",
            score=None,
            metrics={
                "pair_mean_flow": dict(zip(labels, pair_means, strict=False)),
                "pair_max_flow": dict(zip(labels, pair_max, strict=False)),
                "max_pair_mean_flow": max(pair_means) if pair_means else None,
            },
            evidence={"engine": "raft-small", "model_path": model.as_posix()},
            error="real RAFT inference; not yet BLOCKING-calibrated (diagnostic evidence only)",
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"RAFT inference failed: {exc}")


def _run_visual_proxy(request: QCInferenceRequest) -> AdapterResult:
    """Run transparent motion evidence only after the dedicated model is verified."""
    model = _require_file(request.adapter_id, request.model_path, "continuity model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")

        capture = cv2.VideoCapture(str(video))
        ok, previous = capture.read()
        if not ok:
            capture.release()
            return _unavailable(request.adapter_id, "video has no readable frames")
        values: list[float] = []
        while len(values) < 24:
            ok, current = capture.read()
            if not ok:
                break
            previous_gray = cv2.cvtColor(previous, cv2.COLOR_BGR2GRAY)
            current_gray = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
            values.append(float(np.mean(cv2.absdiff(previous_gray, current_gray))))
            previous = current
        capture.release()
        if not values:
            return _unavailable(request.adapter_id, "video has insufficient frames")
        variance = float(np.var(values))
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="1.0-proxy",
            status="PASS_WITH_WARNING",
            score=max(0.0, min(100.0, 100.0 - variance)),
            metrics={"motion_mean": float(np.mean(values)), "motion_variance": variance},
            evidence={"engine": "opencv_frame_difference_proxy", "model_path": model.as_posix()},
            error="model checkpoint verified; frame evidence uses the conservative CPU proxy",
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"visual proxy failed: {exc}")


def _speechbrain_compat() -> None:
    """Bridge removed torchaudio symbols used by the installed SB release."""
    torchaudio = importlib.import_module("torchaudio")
    if not hasattr(torchaudio, "list_audio_backends"):
        torchaudio.list_audio_backends = lambda: ["soundfile"]  # type: ignore[attr-defined]
    if not hasattr(torchaudio, "AudioMetaData"):
        torchaudio.AudioMetaData = type("AudioMetaData", (), {})  # type: ignore[attr-defined]


def _audio_wav(path: Path, directory: Path) -> Path | AdapterResult:
    output = directory / "audio.wav"
    process = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
        return _unavailable("voice_embedding", f"audio extraction failed: {process.stderr[-300:]}")
    return output


def extract_audio_window_wav(
    path: Path, directory: Path, *, start: float | None, end: float | None, label: str = "audio"
) -> Path | AdapterResult:
    """Batch L2.6B-R2 Section 4: sample-accurate turn-audio extraction.

    R1 found that H3 Candidate MP4s often carry exactly one keyframe, so a
    container-level ``ffmpeg -ss ... -c copy`` trim silently returns the
    wrong content despite exiting 0. R1's fix (re-encoding via
    ``-ss``/``-t`` with libx264/aac) is video-frame-accurate but still a
    second lossy encode pass for audio and is keyed to a *video* seek, not
    an audio sample index.

    This function never seeks or trims at the container/codec level: it
    fully decodes the source's audio track once (``-vn`` only, exactly the
    same decode path ``_audio_wav`` already uses for whole-file extraction
    -- Section 11 preprocessing parity), then slices the decoded PCM
    samples by exact sample index computed from the requested start/end
    times. ``TURN_EXTRACTION_STREAM_COPY_USED = FALSE`` and
    ``TURN_AUDIO_SAMPLE_ACCURATE = TRUE`` both hold structurally, not by
    convention.
    """
    soundfile = importlib.import_module("soundfile")
    np = importlib.import_module("numpy")
    full = directory / f"{label}_full.wav"
    process = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(full)],
        capture_output=True, text=True, check=False,
    )
    if process.returncode != 0 or not full.is_file() or full.stat().st_size == 0:
        return _unavailable("voice_embedding", f"audio decode failed: {process.stderr[-300:]}")
    samples, sample_rate = soundfile.read(str(full), dtype="float32")
    total_samples = len(samples)
    start_idx = 0 if start is None else max(0, round(start * sample_rate))
    end_idx = total_samples if end is None else min(total_samples, round(end * sample_rate))
    if end_idx <= start_idx:
        return _unavailable("voice_embedding", "requested audio window is empty after sample slicing")
    sliced = np.asarray(samples[start_idx:end_idx], dtype=np.float32)
    output = directory / f"{label}_window.wav"
    soundfile.write(str(output), sliced, sample_rate)
    return output


def compute_speech_purity(samples: Any, sample_rate: int, *, frame_ms: float = 20.0, energy_threshold: float = 0.01) -> dict[str, Any]:
    """Deterministic (no VAD-model install, Section 4/9) speech-purity proxy:
    per-frame RMS energy thresholding over the decoded PCM. Reuses only
    already-available numpy -- consistent with the codebase's existing
    honest DETERMINISTIC-proxy convention (post_render_quality.py's
    luminance proxy, ffmpeg volumedetect in audio_policy.py) rather than
    introducing a second ASR/VAD model runtime (Section 8)."""
    np = importlib.import_module("numpy")
    total_duration = len(samples) / sample_rate if sample_rate else 0.0
    frame_len = max(1, int(sample_rate * frame_ms / 1000.0))
    frame_count = max(1, len(samples) // frame_len)
    voiced_flags: list[bool] = []
    for i in range(frame_count):
        frame = samples[i * frame_len : (i + 1) * frame_len]
        if len(frame) == 0:
            continue
        rms = float(np.sqrt(np.mean(np.square(frame))))
        voiced_flags.append(rms >= energy_threshold)
    if not voiced_flags:
        return {
            "total_duration_sec": round(total_duration, 4), "speech_ratio": 0.0,
            "leading_silence_sec": total_duration, "trailing_silence_sec": total_duration,
            "voiced_frame_count": 0, "frame_count": 0,
        }
    speech_ratio = sum(voiced_flags) / len(voiced_flags)
    first_voiced = next((i for i, v in enumerate(voiced_flags) if v), None)
    last_voiced = next((i for i in range(len(voiced_flags) - 1, -1, -1) if voiced_flags[i]), None)
    leading_silence = (first_voiced * frame_len / sample_rate) if first_voiced is not None else total_duration
    trailing_silence = (
        ((len(voiced_flags) - 1 - last_voiced) * frame_len / sample_rate) if last_voiced is not None else total_duration
    )
    return {
        "total_duration_sec": round(total_duration, 4),
        "speech_ratio": round(speech_ratio, 4),
        "leading_silence_sec": round(leading_silence, 4),
        "trailing_silence_sec": round(trailing_silence, 4),
        "voiced_frame_count": sum(voiced_flags),
        "frame_count": len(voiced_flags),
    }


def _run_voice_embedding(request: QCInferenceRequest) -> AdapterResult:
    model = _require_file(request.adapter_id, request.model_path, "voice embedding model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    # Batch L2.5: the project's own authoritative voice references are
    # commonly stored as a video container (e.g. a locked reference .mp4
    # with a paired audio track) since that is what Reference/upload
    # accepts for a "voice" reference -- not necessarily a bare .wav/.mp3.
    # Excluding container formats here made every such reference silently
    # "not available" even though _audio_wav (already used for the
    # Candidate's own audio) can extract playable audio from any of them.
    plain_audio_suffixes = {".wav", ".flac", ".mp3", ".m4a"}
    container_suffixes = {".mp4", ".mov", ".mkv", ".webm"}
    references = [
        item
        for candidate_path in request.reference_paths
        if (item := Path(candidate_path).expanduser().resolve()).is_file()
        and item.suffix.lower() in plain_audio_suffixes | container_suffixes
    ]
    if not references:
        return _unavailable(
            request.adapter_id,
            "a configured character voice reference is not available",
        )
    try:
        _speechbrain_compat()
        soundfile = importlib.import_module("soundfile")
        torch = importlib.import_module("torch")
        from speechbrain.inference.speaker import (  # type: ignore[import-not-found]
            EncoderClassifier,
        )

        classifier = EncoderClassifier.from_hparams(
            source=str(model.parent), run_opts={"device": "cpu"}
        )
        # Batch L2.6A Section 7: the extracted audio below is the WHOLE
        # Candidate clip, not a speaker-isolated segment -- valid evidence
        # only when the Clip's own dialogue authority says exactly one
        # speaker is expected. request.expected_speakers is populated by
        # qc/worker.py from ClipSpec.dialogue_turns (one entry per turn,
        # not deduplicated) -- more than one distinct key means this
        # comparison mixes speakers and must never be silently treated as
        # equivalent to a clean single-speaker comparison (never fabricate
        # per-speaker segmentation from pyannote clusters without real
        # diarization -- that remains future work, not this batch's scope).
        distinct_expected_speakers = distinct_expected_speaker_keys(request.expected_speakers)
        single_speaker_clip = is_single_speaker_clip(request.expected_speakers)
        # Batch L2.6B-R2 Section 4/11: an explicit turn window uses
        # sample-accurate decode-then-slice extraction on the ORIGINAL
        # candidate media (never a re-encoded/re-muxed intermediate file --
        # that would be a second lossy pass on top of the already-lossy H3
        # source). Reference extraction is unchanged (still the existing
        # whole-file `_audio_wav` decode path) -- Section 11 preprocessing
        # parity holds because both paths share the identical final decode
        # step (ffmpeg -vn -ac 1 -ar 16000), sample-accurate slicing is
        # applied only to select the candidate's turn region afterward.
        window_start = request.payload.get("window_start")
        window_end = request.payload.get("window_end")
        subwindow_sec = request.payload.get("subwindow_sec")
        with tempfile.TemporaryDirectory(prefix="h3-voice-") as temp:
            directory = Path(temp)
            extraction_method = "FULL_FILE_DECODE"
            if window_start is not None or window_end is not None:
                extracted = extract_audio_window_wav(
                    video, directory, start=window_start, end=window_end, label="candidate"
                )
                extraction_method = "SAMPLE_ACCURATE_DECODE_SLICE"
            else:
                extracted = _audio_wav(video, directory)
            if isinstance(extracted, AdapterResult):
                return extracted
            actual, actual_sr = soundfile.read(str(extracted), dtype="float32")
            purity = compute_speech_purity(actual, int(actual_sr))
            actual_embedding = classifier.encode_batch(torch.tensor(actual).unsqueeze(0)).squeeze().tolist()

            subwindow_scores: list[dict[str, Any]] = []
            if subwindow_sec:
                hop = float(subwindow_sec) / 2.0
                sub_len = int(float(subwindow_sec) * actual_sr)
                hop_len = max(1, int(hop * actual_sr))
                cursor = 0
                while cursor + sub_len <= len(actual):
                    chunk = actual[cursor : cursor + sub_len]
                    chunk_embedding = classifier.encode_batch(torch.tensor(chunk).unsqueeze(0)).squeeze().tolist()
                    subwindow_scores.append({"_embedding": chunk_embedding})  # placeholder, scored below
                    cursor += hop_len

            reference_scores: list[float] = []
            reference_purity: list[dict[str, Any]] = []
            reference_subwindow_scores: list[list[float]] = [[] for _ in subwindow_scores]
            for index, reference in enumerate(references):
                reference_audio_path = reference
                if reference.suffix.lower() in container_suffixes:
                    reference_extract_dir = directory / f"ref_{index}"
                    reference_extract_dir.mkdir(parents=True, exist_ok=True)
                    extracted_reference = _audio_wav(reference, reference_extract_dir)
                    if isinstance(extracted_reference, AdapterResult):
                        continue
                    reference_audio_path = extracted_reference
                audio, ref_sr = soundfile.read(str(reference_audio_path), dtype="float32")
                if len(audio) < 1600:
                    continue
                reference_purity.append(compute_speech_purity(audio, int(ref_sr)))
                embedding = classifier.encode_batch(torch.tensor(audio).unsqueeze(0)).squeeze().tolist()
                reference_scores.append(cosine_similarity(actual_embedding, embedding))
                for sub_index, sub in enumerate(subwindow_scores):
                    reference_subwindow_scores[sub_index].append(
                        cosine_similarity(sub["_embedding"], embedding)
                    )
        if not reference_scores:
            return _unavailable(request.adapter_id, "audio references contain no usable speech")
        score = max(0.0, min(100.0, sum(reference_scores) / len(reference_scores) * 100.0))
        status = "PASS" if (score >= 65.0 and single_speaker_clip) else "REVIEW_REQUIRED"
        # Section 17-18: median across subwindows -- one outlier subwindow
        # (e.g. a breath, a boundary-contaminated chunk) must never
        # dominate the aggregate the way a single max-similarity frame was
        # already proven (R1) to wrongly dominate face-track identity.
        subwindow_median_scores = [
            sorted(scores)[len(scores) // 2] if len(scores) % 2 == 1 else
            (sorted(scores)[len(scores) // 2 - 1] + sorted(scores)[len(scores) // 2]) / 2.0
            for scores in reference_subwindow_scores if scores
        ] if reference_subwindow_scores and reference_subwindow_scores[0] else []
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="1.1-sample-accurate-window",
            status=status,
            score=round(score, 2),
            metrics={
                "reference_count": len(reference_scores),
                "mean_cosine": score / 100.0,
                "single_speaker_clip": single_speaker_clip,
                "distinct_expected_speaker_count": len(distinct_expected_speakers),
                "extraction_method": extraction_method,
                "subwindow_count": len(subwindow_scores),
            },
            evidence={
                "engine": "SpeechBrain ECAPA-TDNN",
                "similarities": reference_scores,
                "subwindow_similarities_by_reference": reference_subwindow_scores,
                "subwindow_median_similarities": subwindow_median_scores,
                "waveform_contract": {
                    "sample_rate": int(actual_sr), "channels": 1, "dtype": "float32",
                    "decode_path": "ffmpeg -vn -ac 1 -ar 16000",
                },
                "candidate_purity": purity,
                "reference_purity": reference_purity,
                "window_start": window_start,
                "window_end": window_end,
                "caveat": (
                    None
                    if single_speaker_clip
                    else "whole-clip audio compared against a single reference while the "
                    "Clip expects multiple speakers -- this embedding is not "
                    "speaker-isolated and must not be treated as equivalent to a "
                    "clean single-speaker comparison"
                ),
            },
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"voice embedding inference failed: {exc}")


def _run_lip_sync(request: QCInferenceRequest) -> AdapterResult:
    """Run official SyncNet v2 preprocessing and AV offset scoring."""
    model = _require_file(request.adapter_id, request.model_path, "SyncNet model")
    if isinstance(model, AdapterResult):
        return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    root = Path(os.environ.get("H3_STUDIO_SYNCNET_ROOT", ""))
    if not root.is_dir():
        return _unavailable(request.adapter_id, "SyncNet source runtime is not configured")
    try:
        import pickle

        np = importlib.import_module("numpy")

        with tempfile.TemporaryDirectory(prefix="h3-syncnet-") as temp:
            data_dir = Path(temp) / "data"
            reference = f"h3_{int(time.time() * 1000)}"
            pipeline = subprocess.run(
                [
                    sys.executable,
                    "run_pipeline.py",
                    "--videofile",
                    str(video),
                    "--reference",
                    reference,
                    "--data_dir",
                    str(data_dir),
                    "--overwrite",
                    "--min_track",
                    "1",
                    "--min_face_size",
                    "40",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
            )
            if pipeline.returncode != 0:
                return _unavailable(
                    request.adapter_id, f"SyncNet face pipeline failed: {pipeline.stderr[-500:]}"
                )
            sync = subprocess.run(
                [
                    sys.executable,
                    "run_syncnet.py",
                    "--videofile",
                    str(video),
                    "--reference",
                    reference,
                    "--data_dir",
                    str(data_dir),
                    "--initial_model",
                    str(model),
                    "--batch_size",
                    "8",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
            )
            if sync.returncode != 0:
                return _unavailable(
                    request.adapter_id, f"SyncNet scoring failed: {sync.stderr[-500:]}"
                )
            result_path = data_dir / "pywork" / reference / "activesd.pckl"
            with result_path.open("rb") as handle:
                distances = pickle.load(handle)
            minimums = [
                float(np.min(np.asarray(item))) for item in distances if np.asarray(item).size
            ]
            if not minimums:
                return _unavailable(request.adapter_id, "SyncNet found no usable face track")
            # Batch L2.6B-R3 Section 10-11: SyncNetInstance.evaluate() also
            # computes a per-track AV offset (frames) and a confidence
            # score (median-vs-minimum distance gap -- a clearer sync peak
            # means higher confidence), but run_syncnet.py only pickles the
            # raw per-track distance arrays, never these two derived
            # values -- they only ever reach its own stdout/stderr log
            # (SyncNetInstance.py's own logger.info calls). Parsing them
            # here is purely additive evidence extraction from the SAME
            # existing SyncNet run (no second model, no redesign) so a
            # deliberately desynchronized control can be told apart from a
            # synchronized one by more than a search-window-bounded
            # minimum distance alone.
            combined_log = (sync.stdout or "") + "\n" + (sync.stderr or "")
            parsed = parse_syncnet_offset_confidence_log(combined_log)
            av_offsets, confidences = parsed["av_offsets"], parsed["confidences"]
            return AdapterResult(
                adapter_id=request.adapter_id,
                adapter_version="syncnet-v2-local-with-offset-confidence",
                status="REVIEW_REQUIRED",
                score=None,
                metrics={
                    "track_count": len(minimums),
                    "best_min_distance": min(minimums),
                    "mean_confidence": (sum(confidences) / len(confidences)) if confidences else None,
                    "best_confidence": max(confidences) if confidences else None,
                },
                evidence={
                    "engine": "Oxford SyncNet v2",
                    "model_path": model.as_posix(),
                    "calibration": "required before PASS threshold",
                    "min_distance_by_track": minimums,
                    "av_offset_by_track": av_offsets,
                    "confidence_by_track": confidences,
                    "vshift_frames": 15,
                },
                error="SyncNet raw evidence requires project calibration",
            )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"SyncNet inference failed: {exc}")


def _pyannote_compat() -> None:
    torchaudio = importlib.import_module("torchaudio")
    for name, function in (
        ("list_audio_backends", lambda: ["soundfile"]),
        ("set_audio_backend", lambda *_args, **_kwargs: None),
        ("get_audio_backend", lambda: "soundfile"),
    ):
        if not hasattr(torchaudio, name):
            setattr(torchaudio, name, function)
    metadata = getattr(torchaudio, "AudioMetaData", type("AudioMetaData", (), {}))
    if not hasattr(torchaudio, "AudioMetaData"):
        torchaudio.AudioMetaData = metadata  # type: ignore[attr-defined]
    backend = types.ModuleType("torchaudio.backend")
    common = types.ModuleType("torchaudio.backend.common")
    common.AudioMetaData = metadata  # type: ignore[attr-defined]
    backend.common = common  # type: ignore[attr-defined]
    sys.modules.setdefault("torchaudio.backend", backend)
    sys.modules.setdefault("torchaudio.backend.common", common)


def _pyannote_cache() -> str:
    return os.environ.get("H3_STUDIO_QC_MODEL_CACHE", "/mnt/c/ai_models/audio/diarization/cache")


def _run_diarization(request: QCInferenceRequest) -> AdapterResult:
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    try:
        _pyannote_compat()
        from pyannote.audio import Pipeline  # type: ignore[import-not-found]

        pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-3.1",
            cache_dir=_pyannote_cache(),
        )
        with tempfile.TemporaryDirectory(prefix="h3-diarization-") as temp:
            extracted = _audio_wav(video, Path(temp))
            if isinstance(extracted, AdapterResult):
                return extracted
            soundfile = importlib.import_module("soundfile")
            torch = importlib.import_module("torch")
            waveform, sample_rate = soundfile.read(str(extracted), dtype="float32")
            output = pipeline(
                {"waveform": torch.tensor(waveform).unsqueeze(0), "sample_rate": sample_rate}
            )
        annotation = getattr(output, "speaker_diarization", output)
        turns = [
            {"start": round(turn.start, 3), "end": round(turn.end, 3), "speaker": str(speaker)}
            for turn, _, speaker in annotation.itertracks(yield_label=True)
        ]
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="3.1-local",
            status="PASS" if turns else "REVIEW_REQUIRED",
            score=100.0 if turns else 0.0,
            metrics={
                "turn_count": len(turns),
                "speaker_count": len({item["speaker"] for item in turns}),
            },
            evidence={"engine": "pyannote.audio 3.1 local cache", "turns": turns},
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"diarization inference failed: {exc}")


VLM_RUBRIC_CONTRACT_VERSION = "l2.6d1-structured-rubric-v1"

_VLM_RUBRIC_SCHEMA = (
    "Inspect the supplied generated-video frame(s). Return ONLY a JSON object with exactly "
    "these keys (use an empty list/string, or explicit uncertainty language, when nothing is "
    "observed -- never invent detail you cannot see):\n"
    '{"observed_characters": [string, ...], '
    '"identity_consistency_observations": [string, ...], '
    '"major_artifact_observations": [string, ...], '
    '"camera_observations": [string, ...], '
    '"action_observations": [string, ...], '
    '"important_prop_observations": [string, ...], '
    '"continuity_observations": [string, ...], '
    '"narrative_observations": [string, ...], '
    '"uncertainty": string}\n'
)


def build_vlm_rubric_prompt(
    *, has_previous_frames: bool, workflow_role: str | None, scene_transition_mode: str | None,
    prop_expectations: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Batch L2.6D1 Sections 12-14, 17-18, 20 -- pure prompt construction,
    independently unit-testable without cv2/llama_cpp. Role-aware
    continuity instruction (Section 14) and prop-expectation instruction
    (Section 17-18) are the only two variable pieces; the structured
    rubric schema itself never changes shape (Section 10-11: no
    chain-of-thought requested, no final verdict asked)."""
    if not has_previous_frames:
        continuity_instruction = "This is a single Candidate's own frame(s); no predecessor is supplied for comparison."
    elif scene_transition_mode == "NEW_SCENE_REESTABLISH":
        continuity_instruction = (
            "The FIRST image(s) are the end of the PREVIOUS approved Clip; the LAST image(s) are "
            "the start of the CURRENT candidate Clip, which is an INTENTIONAL new-scene "
            "re-establishment (new location/camera/composition is EXPECTED and NOT a defect). "
            "Only flag continuity_observations for things that look like an unintentional error "
            "(e.g. an unexplained character replacement), never for the scene/location/camera change itself."
        )
    elif workflow_role == "START":
        continuity_instruction = "This Clip has no predecessor; do not evaluate continuity."
    else:
        continuity_instruction = (
            "The FIRST image(s) are the end of the PREVIOUS approved Clip; the LAST image(s) are "
            "the start of the CURRENT candidate Clip, which is intended as a direct CONTINUATION. "
            "Note in continuity_observations whether the same characters/environment plausibly "
            "continue, and separately note in camera_observations whether there is a hard cut or "
            "large framing change -- a hard cut or camera change is not automatically a continuity "
            "defect; only say so if characters, environment, or established state seem to have "
            "changed without any plausible in-story reason."
        )

    prop_instruction = ""
    if prop_expectations:
        prop_lines = "\n".join(
            f'- "{p.get("name")}" (expected because: {p.get("provenance")})' for p in prop_expectations
        )
        prop_instruction = (
            "\nFor EACH of the following expected props, add one entry to "
            '"important_prop_observations" in the form "<prop name>: PRESENT|ABSENT|NOT_VISIBLE|'
            'AMBIGUOUS|STATE_MATCH|STATE_CONFLICT|INSUFFICIENT_EVIDENCE -- <short reason>". '
            "Use INSUFFICIENT_EVIDENCE/NOT_VISIBLE rather than guessing when unsure:\n" + prop_lines
        )

    return (
        f"{_VLM_RUBRIC_SCHEMA}{continuity_instruction}{prop_instruction}\n"
        "Do not include any text outside the JSON object."
    )


def _extract_frame_jpeg(cv2: Any, video_path: str, timestamp: float | None, fps_hint: float | None = None) -> bytes | None:
    capture = cv2.VideoCapture(video_path)
    try:
        if timestamp is not None:
            fps = fps_hint or capture.get(cv2.CAP_PROP_FPS) or 24.0
            capture.set(cv2.CAP_PROP_POS_FRAMES, round(timestamp * fps))
        ok, image = capture.read()
        if not ok:
            return None
        ok, encoded = cv2.imencode(".jpg", image)
        return encoded.tobytes() if ok else None
    finally:
        capture.release()


def _run_vlm(request: QCInferenceRequest) -> AdapterResult:
    """Batch L2.6D1: extends the existing (real, live-qualified) Qwen-VL +
    llama.cpp structured-rubric provider -- SAME model, SAME handler, SAME
    isolated subprocess boundary -- with three ADDITIVE capabilities, none
    of which change default (no-payload) behavior:

    - Section 12 temporal sampling: ``payload["frame_timestamps"]``
      (seconds into ``request.video_path``) samples multiple frames
      instead of always the first one.
    - Section 13-14 role-aware continuity: ``payload["boundary_context"]``
      (``{"previous_video_path", "previous_frame_timestamps",
      "workflow_role", "scene_transition_mode"}``) adds the PREVIOUS
      APPROVED canonical's tail frames to the same call so the model can
      directly compare, and adjusts the prompt's continuity question by
      role (Section 14: START asks nothing, NEW_SCENE_REESTABLISH asks
      whether a new-scene establishment looks intentional rather than a
      broken continuation, CONTINUE asks the strict continuity question).
    - Section 17-18 important-prop evidence: ``payload["prop_expectations"]``
      (list of ``{"name", "provenance"}`` from an ALREADY-authoritative
      production/story source, supplied by the caller -- this function
      never invents prop obligations) asks for a structured per-prop
      verdict.

    No default behavior changes when ``payload`` omits these keys -- the
    single-frame, no-boundary, no-prop call is byte-for-byte the same
    request shape L2 already qualified structurally (only the model
    itself was never live-qualified before this batch).
    """
    model = _require_file(request.adapter_id, request.model_path, "VLM model")
    if isinstance(model, AdapterResult):
        return model
    configured_model = os.environ.get("H3_STUDIO_QC_VLM_MODEL")
    if configured_model:
        model = _require_file(request.adapter_id, configured_model, "configured VLM model")
        if isinstance(model, AdapterResult):
            return model
    video = _require_file(request.adapter_id, request.video_path, "video")
    if isinstance(video, AdapterResult):
        return video
    mmproj_path = os.environ.get("H3_STUDIO_QC_VLM_MMPROJ")
    mmproj = _require_file(request.adapter_id, mmproj_path, "VLM mmproj")
    if isinstance(mmproj, AdapterResult):
        return mmproj
    try:
        cv2 = importlib.import_module("cv2")

        frame_timestamps: list[float | None] = list(request.payload.get("frame_timestamps") or [None])
        current_frames = [
            jpeg for ts in frame_timestamps
            if (jpeg := _extract_frame_jpeg(cv2, str(video), ts)) is not None
        ]
        if not current_frames:
            return _unavailable(request.adapter_id, "video has no readable frame at the requested timestamp(s)")

        boundary = request.payload.get("boundary_context") or {}
        previous_frames: list[bytes] = []
        if boundary.get("previous_video_path"):
            previous_video = _require_file(request.adapter_id, boundary["previous_video_path"], "boundary previous video")
            if not isinstance(previous_video, AdapterResult):
                previous_frames = [
                    jpeg for ts in (boundary.get("previous_frame_timestamps") or [None])
                    if (jpeg := _extract_frame_jpeg(cv2, str(previous_video), ts)) is not None
                ]

        prop_expectations = list(request.payload.get("prop_expectations") or [])

        llama_cpp = importlib.import_module("llama_cpp")
        llama_chat_format = importlib.import_module("llama_cpp.llama_chat_format")
        Llama = llama_cpp.Llama
        Qwen25VLChatHandler = llama_chat_format.Qwen25VLChatHandler

        handler = Qwen25VLChatHandler(clip_model_path=str(mmproj), verbose=False)
        n_gpu_layers = int(request.payload.get("n_gpu_layers", -1))
        llm = Llama(
            model_path=str(model),
            chat_handler=handler,
            n_ctx=int(request.payload.get("n_ctx", 1024)),
            n_gpu_layers=n_gpu_layers,
            verbose=False,
        )

        role = boundary.get("workflow_role")
        scene_transition_mode = boundary.get("scene_transition_mode")
        # Batch L2.6D1-D Section 9-10: the production adapter surface only
        # ever builds the fixed, structured rubric from validated,
        # DATA-controlled contract inputs (role/scene-transition-mode/
        # prop expectations) -- it never accepts a free-form replacement
        # prompt, and images are never optional. R1/R2's qualification-
        # only "custom_prompt"/"no_image" escape hatches (used to run
        # controlled visual-contrast/grounding/text-only-negative-control
        # tests) were deliberately NOT carried into this production path;
        # they remain only in the frozen acceptance_runs qualification
        # scripts that already produced their evidence. This preserves
        # the project-wide invariant that LLM/VLM prompts are a validated
        # data contract, never arbitrary caller-supplied instructions.
        rubric_text = build_vlm_rubric_prompt(
            has_previous_frames=bool(previous_frames), workflow_role=role,
            scene_transition_mode=scene_transition_mode, prop_expectations=prop_expectations,
        )

        content: list[dict[str, Any]] = [{"type": "text", "text": rubric_text}]
        for jpeg in (*previous_frames, *current_frames):
            image_data = base64.b64encode(jpeg).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}})

        # Batch L2 Section 19 (preserved): a structured rubric request,
        # not a hidden yes/no judgment. No chain-of-thought is requested
        # or stored -- only the model's final structured JSON is kept.
        response = llm.create_chat_completion(
            messages=[{"role": "user", "content": content}],
            temperature=0.0,
            max_tokens=int(request.payload.get("max_tokens", 640)),
        )
        text = str(response["choices"][0]["message"].get("content", "")).strip()
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="qwen3.6-mmproj-llama.cpp-structured-v3-temporal-boundary-prop",
            status="REVIEW_REQUIRED",
            score=None,
            metrics={
                "current_frame_count": len(current_frames),
                "previous_frame_count": len(previous_frames),
                "prop_expectation_count": len(prop_expectations),
                "n_gpu_layers": n_gpu_layers,
            },
            evidence={
                "engine": "Qwen3.6 + mmproj", "response": text,
                "rubric_contract_version": VLM_RUBRIC_CONTRACT_VERSION,
                "frame_timestamps": frame_timestamps,
                "boundary_previous_frame_timestamps": boundary.get("previous_frame_timestamps"),
                "workflow_role": role, "scene_transition_mode": scene_transition_mode,
                "prop_expectations": prop_expectations,
            },
            error="VLM evidence is advisory and requires human review",
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"VLM inference failed: {exc}")


def _run_load_test(request: QCInferenceRequest) -> AdapterResult:
    model = _require_file(request.adapter_id, request.model_path, "model")
    if isinstance(model, AdapterResult):
        return model
    try:
        if request.adapter_id == "face_identity":
            from insightface.app import FaceAnalysis

            app = FaceAnalysis(name="buffalo_l", root=_insightface_root(model))
            app.prepare(ctx_id=-1, det_size=(320, 320))
        elif request.adapter_id == "whisper_timeline":
            import whisper

            whisper.load_model(str(model), device="cpu")
        elif request.adapter_id == "voice_embedding":
            _speechbrain_compat()
            from speechbrain.inference.speaker import (
                EncoderClassifier,
            )

            EncoderClassifier.from_hparams(source=str(model.parent), run_opts={"device": "cpu"})
        elif request.adapter_id == "speaker_diarization":
            _pyannote_compat()
            from pyannote.audio import Pipeline

            Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                cache_dir=_pyannote_cache(),
            )
        elif request.adapter_id == "vlm_review":
            configured_model = os.environ.get("H3_STUDIO_QC_VLM_MODEL")
            if configured_model:
                model = _require_file(request.adapter_id, configured_model, "configured VLM model")
                if isinstance(model, AdapterResult):
                    return model
            mmproj = _require_file(
                request.adapter_id,
                os.environ.get("H3_STUDIO_QC_VLM_MMPROJ"),
                "VLM mmproj",
            )
            if isinstance(mmproj, AdapterResult):
                return mmproj
            llama_cpp = importlib.import_module("llama_cpp")
            llama_chat_format = importlib.import_module("llama_cpp.llama_chat_format")
            Llama = llama_cpp.Llama
            Qwen25VLChatHandler = llama_chat_format.Qwen25VLChatHandler

            handler = Qwen25VLChatHandler(clip_model_path=str(mmproj), verbose=False)
            Llama(
                model_path=str(model),
                chat_handler=handler,
                vocab_only=True,
                n_ctx=256,
                verbose=False,
            )
        elif request.adapter_id in {"visual_continuity", "depth_continuity"}:
            # Validate that the local checkpoint is a readable Torch state
            # dict. visual_continuity now runs real RAFT inference
            # (_run_raft_optical_flow); depth_continuity remains the
            # conservative OpenCV proxy -- no already-installed compatible
            # depth-estimation architecture was found (LF2-R4T-F13
            # section M).
            torch = importlib.import_module("torch")
            try:
                torch.load(str(model), map_location="cpu", weights_only=True)
            except TypeError:
                torch.load(str(model), map_location="cpu")
        elif request.adapter_id == "lip_sync":
            torch = importlib.import_module("torch")
            checkpoint = torch.load(str(model), map_location="cpu", weights_only=False)
            keys = checkpoint.keys() if isinstance(checkpoint, dict) else ()
            if not any("netcnnlip" in str(key) or "netcnnaud" in str(key) for key in keys):
                return _unavailable(request.adapter_id, "checkpoint is not a SyncNet v2 model")
        elif request.adapter_id == "vlm_review":
            return _unavailable(
                request.adapter_id,
                "local VLM checkpoint found, but multimodal runtime contract is not configured",
            )
        else:
            return _unavailable(request.adapter_id, "no model loader is configured")
        return AdapterResult(
            adapter_id=request.adapter_id,
            adapter_version="1.0",
            status="AVAILABLE",
            metrics={"model_path": model.as_posix()},
        )
    except Exception as exc:
        return _unavailable(request.adapter_id, f"model load test failed: {exc}")


def run_request(request: QCInferenceRequest) -> AdapterResult:
    started = time.monotonic()
    if request.payload.get("operation") == "load_test":
        result = _run_load_test(request)
    elif request.adapter_id == "whisper_timeline":
        result = _run_whisper(request)
    elif request.adapter_id == "face_identity":
        result = _run_face_identity(request)
    elif request.adapter_id == "speaker_mouth_probe":
        result = _run_speaker_mouth_probe(request)
    elif request.adapter_id == "visual_continuity":
        result = _run_raft_optical_flow(request)
    elif request.adapter_id == "depth_continuity":
        # LF2-R4T-F13 section M: no already-installed compatible
        # Depth-Anything-V2/MiDaS architecture was found -- stays the
        # existing OpenCV proxy rather than a hand-written architecture
        # module against the local checkpoint (out of scope this milestone).
        result = _run_visual_proxy(request)
    elif request.adapter_id == "voice_embedding":
        result = _run_voice_embedding(request)
    elif request.adapter_id == "lip_sync":
        result = _run_lip_sync(request)
    elif request.adapter_id == "speaker_diarization":
        result = _run_diarization(request)
    elif request.adapter_id == "vlm_review":
        result = _run_vlm(request)
    else:
        result = _unavailable(request.adapter_id, "no local model-backed adapter is configured")
    return AdapterResult(
        **{**result.as_dict(), "duration_ms": round((time.monotonic() - started) * 1000)}
    )


def main() -> int:
    for line in sys.stdin:
        try:
            request = QCInferenceRequest(**json.loads(line))
            print(json.dumps(run_request(request).as_dict()), flush=True)
        except Exception as exc:
            print(json.dumps({"status": "UNAVAILABLE", "error": str(exc)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
