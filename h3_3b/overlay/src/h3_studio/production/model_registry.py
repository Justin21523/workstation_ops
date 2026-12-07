from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import ModelArtifact

MODEL_EXTENSIONS = frozenset(
    {
        ".safetensors",
        ".ckpt",
        ".pt",
        ".pth",
        ".bin",
        ".gguf",
        ".onnx",
        ".engine",
        ".pkl",
        ".h5",
        ".t7",
        ".model",
    }
)
EXCLUDED_PARTS = frozenset({".git", ".cache", ".locks", "blobs", "xet", "__pycache__"})
EXCLUDED_SUFFIXES = (".incomplete", ".corrupted", ".lock", ".metadata")


@dataclass(frozen=True, slots=True)
class DiscoveredModel:
    path: Path
    display_name: str
    category: str
    capabilities: tuple[str, ...]
    revision: str
    size_bytes: int


def _is_excluded(path: Path) -> bool:
    return bool(EXCLUDED_PARTS.intersection(path.parts)) or path.name.endswith(EXCLUDED_SUFFIXES)


def _classify(path: Path) -> tuple[str, tuple[str, ...]]:
    value = path.as_posix().lower()
    if path.name.lower() in {"sfd_face.pth", "s3fd.pth"}:
        return "FACE_IDENTITY", ("FACE_IDENTITY",)
    # Multimodal projector files are part of a VLM pair.  Check this before
    # the generic LLM/Qwen match so ``mmproj-F16.gguf`` is not misclassified.
    if "mmproj" in path.name.lower() or "/language/vlm/" in value:
        return "VLM", ("VLM",)
    if any(token in value for token in ("whisper", "faster-whisper", "vibevoice", "asr")):
        return "ASR", ("ASR",)
    if any(token in value for token in ("pyannote", "diar", "speaker-diar")):
        return "DIARIZATION", ("DIARIZATION",)
    if any(token in value for token in ("ecapa", "wavlm", "speaker", "voice_embedding")):
        return "SPEAKER_EMBEDDING", ("SPEAKER_EMBEDDING",)
    if any(
        token in value for token in ("wav2lip", "syncnet", "musetalk", "latentsync", "lip-sync")
    ):
        return "LIP_SYNC", ("LIP_SYNC",)
    if any(
        token in value for token in ("insightface", "arcface", "buffalo", "antelope", "face_id")
    ):
        return "FACE_IDENTITY", ("FACE_IDENTITY",)
    if any(
        token in value for token in ("dino", "clip", "siglip", "visual_embedding", "image_encoder")
    ):
        return "VISUAL_EMBEDDING", ("VISUAL_EMBEDDING",)
    if any(token in value for token in ("depth_anything", "depth_models", "/depth/")):
        return "DEPTH", ("DEPTH",)
    if any(token in value for token in ("raft", "optical", "rife", "flow")):
        return "OPTICAL_FLOW", ("OPTICAL_FLOW",)
    if any(token in value for token in ("xtts", "tts", "rvc", "sovits", "voice")):
        return "TTS", ("TTS",)
    if any(token in value for token in ("vlm", "internvl", "gemma")):
        return "VLM", ("VLM",)
    if any(token in value for token in ("llm", "qwen", "llama", "mistral")):
        return "LLM", ("LLM",)
    if any(
        token in value
        for token in ("minimax-h3", "wan", "ltx", "cogvideo", "diffusion", "checkpoint")
    ):
        return "GENERATION", ("GENERATION",)
    return "OTHER", ()


def iter_model_files(root: Path) -> Iterator[Path]:
    resolved_root = root.expanduser().resolve()
    if not resolved_root.is_dir():
        return
    seen: set[Path] = set()
    for path in resolved_root.rglob("*"):
        if _is_excluded(path) or not path.is_file() or path.suffix.lower() not in MODEL_EXTENSIONS:
            continue
        try:
            resolved = path.resolve()
            if (
                resolved.is_relative_to(resolved_root)
                and resolved.stat().st_size > 0
                and resolved not in seen
            ):
                seen.add(resolved)
                yield resolved
        except OSError:
            continue


def discover_models(root: Path) -> list[DiscoveredModel]:
    discovered: list[DiscoveredModel] = []
    for path in iter_model_files(root):
        category, capabilities = _classify(path)
        discovered.append(
            DiscoveredModel(
                path=path,
                display_name=path.name,
                category=category,
                capabilities=capabilities,
                revision=path.parent.name or "filesystem",
                size_bytes=path.stat().st_size,
            )
        )
    return discovered


def sha256_file(path: Path, *, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def register_models(session: Session, root: Path) -> list[ModelArtifact]:
    """Discover and register local models without downloading or loading them."""
    registered: list[ModelArtifact] = []
    for item in discover_models(root):
        existing = session.scalar(
            select(ModelArtifact).where(
                ModelArtifact.canonical_path == item.path.as_posix(),
                ModelArtifact.revision == item.revision,
            )
        )
        if existing is None:
            existing = ModelArtifact(
                canonical_path=item.path.as_posix(),
                display_name=item.display_name,
                category=item.category,
                capabilities_json=list(item.capabilities),
                revision=item.revision,
                size_bytes=item.size_bytes,
                status="DISCOVERED",
                metadata_json={"root": root.expanduser().resolve().as_posix()},
            )
            session.add(existing)
        else:
            if existing.size_bytes != item.size_bytes:
                existing.status = "STALE"
                existing.verification_error = "file size changed since last registry scan"
                existing.size_bytes = item.size_bytes
            # Keep registry metadata in sync when the classifier gains a more
            # precise capability (for example Qwen's mmproj projector).
            if existing.category != item.category or existing.capabilities_json != list(
                item.capabilities
            ):
                existing.category = item.category
                existing.capabilities_json = list(item.capabilities)
        registered.append(existing)
    session.flush()
    return registered


def verify_model(session: Session, artifact: ModelArtifact) -> ModelArtifact:
    path = Path(artifact.canonical_path)
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            raise OSError("model file is missing or empty")
        artifact.checksum = sha256_file(path)
        artifact.size_bytes = path.stat().st_size
        artifact.status = "CHECKSUM_VERIFIED"
        artifact.verification_error = None
    except OSError as exc:
        artifact.status = "UNAVAILABLE"
        artifact.verification_error = str(exc)[:500]
    return artifact
