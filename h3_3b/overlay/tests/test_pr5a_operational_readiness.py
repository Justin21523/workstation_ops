"""PR-5A / PR-5A.1: operational production readiness gates.

Covers: ASR (Whisper) readiness reporting and fail-closed QC degradation
(no fabricated transcript, no false PASS), ComfyUI H3 compatibility
readiness (matching/mismatching SHA, missing file/root, unreadable file,
unknown), and the pre-submission compatibility guard.

PR-5A.1 policy (see integrations/comfyui/h3_compatibility.py and
core/config.py::AppSettings.resolved_h3_compatibility_root): a REAL H3
submission (any environment other than "test") fails closed on EVERY
non-READY compatibility status -- there is no partially-trusted state.
Code/test/dev paths that never assemble a real ComfyUI tree are kept
unaffected not by weakening that policy, but by never resolving a real
comfyui_root for them in the first place (environment == "test" resolves
to None, which skips the check entirely -- the same established
convention integrations/runtime/service.py already uses for the LLM
startup path).

All generic -- no character-specific logic anywhere in this area.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.orm import Session
from test_candidate_generation import ComfyUIClient, _prepare_start

from h3_studio.core.config import AppSettings
from h3_studio.db.models import ModelArtifact
from h3_studio.integrations.comfyui.h3_compatibility import (
    H3_COMPATIBILITY_BLOCKS_SUBMISSION,
    H3CompatibilityReport,
    check_h3_comfyui_compatibility,
)
from h3_studio.integrations.comfyui.types import PromptSubmission
from h3_studio.production import audio_policy
from h3_studio.production.audio_policy import evaluate_product_silence
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    submit_prepared_candidate_generation,
)
from h3_studio.qc.capabilities import list_adapter_capabilities

# --- ASR readiness (unchanged by PR-5A.1) ---


def test_asr_reports_unavailable_with_no_available_artifact(session: Session) -> None:
    capabilities = {item.adapter_id: item for item in list_adapter_capabilities(session)}
    whisper = capabilities["whisper_timeline"]
    assert whisper.status == "UNAVAILABLE"
    assert whisper.reason  # a structured, non-secret reason string is always present
    assert whisper.model_artifact_id is None
    assert whisper.model_path is None


def test_asr_reports_available_with_a_verified_artifact(session: Session) -> None:
    session.add(
        ModelArtifact(
            display_name="large-v3.pt",
            category="ASR",
            status="AVAILABLE",
            canonical_path="/mnt/c/ai_models/video/whisper/large-v3.pt",
            capabilities_json=["ASR"],
        )
    )
    session.flush()
    capabilities = {item.adapter_id: item for item in list_adapter_capabilities(session)}
    whisper = capabilities["whisper_timeline"]
    assert whisper.status == "AVAILABLE"
    assert whisper.model_artifact_id is not None


def _measurement(*, signal: str) -> audio_policy.AudioSignalMeasurement:
    if signal == "SILENT":
        return audio_policy.AudioSignalMeasurement(
            audio_stream_present=True, duration_sec=5.0, peak_dbfs=-80.0, rms_dbfs=-90.0,
        )
    return audio_policy.AudioSignalMeasurement(
        audio_stream_present=True, duration_sec=5.0, peak_dbfs=-20.0, rms_dbfs=-30.0,
    )


def test_asr_unavailable_never_fabricates_transcript_or_reports_pass(monkeypatch) -> None:
    """Signal is present (real speech-shaped audio) but ASR did not run
    (asr_transcript=None) -- the ONLY correct outcomes are NOT_EVALUATED /
    SIGNAL_PRESENT_ASR_NOT_RUN. Never PASS, never a fabricated transcript."""
    monkeypatch.setattr(
        audio_policy, "measure_audio_signal", lambda _path: _measurement(signal="SIGNAL_PRESENT"),
    )
    evidence = evaluate_product_silence(Path("existing.mp4"), asr_transcript=None)

    assert evidence["product_silence"] == "NOT_EVALUATED"
    assert evidence["product_speech_safety"] == "NOT_EVALUATED"
    assert evidence["code"] == "SIGNAL_PRESENT_ASR_NOT_RUN"
    assert evidence.get("status") != "PASS"
    assert "observed_transcript" not in evidence  # nothing fabricated


def test_asr_silent_signal_is_unaffected_by_asr_availability(monkeypatch) -> None:
    """Sanity: a genuinely SILENT signal is PASS regardless of ASR
    availability -- ASR readiness must not couple to unrelated silent
    Clips (matches the audit's RENDER_READY vs AUTOMATED_LEXICAL_QC_READY
    separation)."""
    monkeypatch.setattr(
        audio_policy, "measure_audio_signal", lambda _path: _measurement(signal="SILENT"),
    )
    evidence = evaluate_product_silence(Path("existing.mp4"), asr_transcript=None)
    assert evidence["status"] == "PASS"
    assert evidence["asr_applicability"] == "NOT_APPLICABLE"


# --- ComfyUI H3 compatibility: pure function-level states (all 6) ---


def _write_h3_file(root: Path, content: bytes) -> Path:
    target = root / "comfy_extras" / "nodes_minimax_h3.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def test_h3_compatibility_matching_sha_is_ready(tmp_path: Path) -> None:
    content = b"# a stand-in for the real qualified H3 patch content\n"
    sha = hashlib.sha256(content).hexdigest()
    _write_h3_file(tmp_path, content)

    report = check_h3_comfyui_compatibility(tmp_path, expected_sha256=sha)
    assert report.status == "READY"
    assert report.observed_sha256 == sha
    assert report.status not in H3_COMPATIBILITY_BLOCKS_SUBMISSION


def test_h3_compatibility_mismatching_sha_is_incompatible(tmp_path: Path) -> None:
    _write_h3_file(tmp_path, b"an unexpectedly modified patch body\n")

    report = check_h3_comfyui_compatibility(tmp_path, expected_sha256="0" * 64)
    assert report.status == "INCOMPATIBLE"
    assert report.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION
    assert report.observed_sha256 is not None
    assert "does not match" in report.reason


def test_h3_compatibility_missing_file_is_blocking(tmp_path: Path) -> None:
    """PR-5A.1: a resolved, real ComfyUI root that lacks the required H3
    file is a DEFINITE missing dependency for a real submission -- this
    blocks (unlike the earlier PR-5A design, which incorrectly treated an
    unconfigured file as non-blocking; the correct fix for dev/test paths
    is to never resolve a real root for them at all, see
    resolved_h3_compatibility_root)."""
    (tmp_path / "comfy_extras").mkdir()
    report = check_h3_comfyui_compatibility(tmp_path)
    assert report.status == "MISSING_FILE"
    assert report.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION


def test_h3_compatibility_missing_root_is_blocking() -> None:
    report = check_h3_comfyui_compatibility(None)
    assert report.status == "MISSING_ROOT"
    assert report.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION


def test_h3_compatibility_unreadable_file_is_blocking(tmp_path: Path, monkeypatch) -> None:
    target = _write_h3_file(tmp_path, b"content")

    real_read_bytes = Path.read_bytes

    def _boom(self: Path) -> bytes:
        if self == target:
            raise OSError("permission denied")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _boom)
    report = check_h3_comfyui_compatibility(tmp_path)
    assert report.status == "UNREADABLE"
    assert report.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION


def test_h3_compatibility_no_expected_hash_configured_is_blocking(tmp_path: Path) -> None:
    """UNKNOWN_COMPATIBILITY: the only current reason code is "no expected
    hash configured to compare against" -- classified MUST_BLOCK_REAL_H3
    (we cannot compute the required compatibility evidence, so we must not
    trust it for a real submission)."""
    _write_h3_file(tmp_path, b"content")
    report = check_h3_comfyui_compatibility(tmp_path, expected_sha256="")
    assert report.status == "UNKNOWN_COMPATIBILITY"
    assert report.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION
    assert "no expected compatibility hash" in report.reason


def test_current_real_environment_h3_compatibility_is_deterministic() -> None:
    """Same real environment probed twice must produce the same status --
    proves determinism, not a live-environment assertion about what that
    status happens to be (that is reported separately in the batch report,
    not asserted in CI)."""
    root = Path("/mnt/c/ai_tools/comfyui")
    first = check_h3_comfyui_compatibility(root)
    second = check_h3_comfyui_compatibility(root)
    assert first.status == second.status
    assert first.observed_sha256 == second.observed_sha256


# --- AppSettings.resolved_h3_compatibility_root: the actual boundary ---


def test_resolved_h3_compatibility_root_is_none_in_test_environment(tmp_path: Path) -> None:
    """The ONLY escape hatch: environment == 'test' skips the check
    entirely by resolving no root at all -- never a weakened blocking
    policy for real environments."""
    settings = AppSettings(environment="test", comfyui_output_root=tmp_path / "output")
    assert settings.resolved_h3_compatibility_root is None


def test_resolved_h3_compatibility_root_uses_fallback_when_no_explicit_override(
    tmp_path: Path,
) -> None:
    """No explicit comfyui_installation_root override, but a valid fallback
    (comfyui_output_root.parent) exists -- this is NOT MISSING_ROOT, it is
    a normally-resolved real root."""
    output_root = tmp_path / "comfyui" / "output"
    settings = AppSettings(
        environment="development", comfyui_output_root=output_root, comfyui_installation_root=None
    )
    assert settings.comfyui_installation_root is None  # explicitly no override (H3-1: the default is comfyui-next)
    resolved = settings.resolved_h3_compatibility_root
    assert resolved is not None
    assert resolved == output_root.resolve().parent


def test_default_compatibility_root_is_the_running_comfyui_next(tmp_path: Path) -> None:
    """H3-1: the production default points at the ComfyUI that actually runs, not at the legacy tree that only
    happens to be the parent of the shared output directory."""
    settings = AppSettings(environment="development", comfyui_output_root=tmp_path / "comfyui" / "output")
    assert settings.resolved_h3_compatibility_root == Path("/mnt/c/ai_tools/comfyui-next").resolve()


def test_expected_hash_is_the_official_v0_47_1_node_file() -> None:
    """H3-1: the contract hash equals the real file of the running comfyui-next tree (official v0.47.1)."""
    from h3_studio.integrations.comfyui.h3_compatibility import H3_COMPATIBILITY_EXPECTED_SHA256

    target = Path("/mnt/c/ai_tools/comfyui-next/comfy_extras/nodes_minimax_h3.py")
    if not target.exists():
        pytest.skip("comfyui-next is not installed on this machine")
    assert hashlib.sha256(target.read_bytes()).hexdigest() == H3_COMPATIBILITY_EXPECTED_SHA256
    report = check_h3_comfyui_compatibility(target.parents[1])
    assert report.status == "READY"


def test_resolved_h3_compatibility_root_honors_explicit_override(tmp_path: Path) -> None:
    explicit_root = tmp_path / "explicit-comfyui-root"
    settings = AppSettings(
        environment="development",
        comfyui_output_root=tmp_path / "unrelated" / "output",
        comfyui_installation_root=explicit_root,
    )
    assert settings.resolved_h3_compatibility_root == explicit_root.resolve()


def test_production_environment_also_enforces_the_gate(tmp_path: Path) -> None:
    settings = AppSettings(environment="production", comfyui_output_root=tmp_path / "output")
    assert settings.resolved_h3_compatibility_root is not None


# --- Pre-submission compatibility guard: full fail-closed policy ---


@pytest.mark.asyncio
async def test_a_real_h3_ready_allows_submission(
    session: Session, tmp_path: Path, monkeypatch,
) -> None:
    content = b"stand-in matching content\n"
    sha = hashlib.sha256(content).hexdigest()
    _write_h3_file(tmp_path, content)

    import h3_studio.production.candidate_generation as candidate_generation_module

    monkeypatch.setattr(
        candidate_generation_module,
        "check_h3_comfyui_compatibility",
        lambda root: check_h3_comfyui_compatibility(root, expected_sha256=sha),
    )

    _clip, prepared = _prepare_start(session, slug="h3-real-ready")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="prompt-ok")

    submission = await submit_prepared_candidate_generation(
        session, client, prepared, comfyui_root=tmp_path,
    )
    assert submission.prompt_id == "prompt-ok"
    assert client.submit.await_count == 1


@pytest.mark.asyncio
async def test_b_real_h3_incompatible_blocks_submission(session: Session, tmp_path: Path) -> None:
    _clip, prepared = _prepare_start(session, slug="h3-incompatible-guard")
    _write_h3_file(tmp_path, b"an unexpectedly modified patch body\n")

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="should-not-be-used")

    with pytest.raises(CandidateGenerationError, match="H3_COMFYUI_INCOMPATIBLE"):
        await submit_prepared_candidate_generation(
            session, client, prepared, comfyui_root=tmp_path,
        )
    assert client.submit.await_count == 0


@pytest.mark.asyncio
async def test_c_real_h3_unreadable_blocks_submission(
    session: Session, tmp_path: Path, monkeypatch,
) -> None:
    target = _write_h3_file(tmp_path, b"content")
    real_read_bytes = Path.read_bytes

    def _boom(self: Path) -> bytes:
        if self == target:
            raise OSError("permission denied")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _boom)

    _clip, prepared = _prepare_start(session, slug="h3-unreadable-guard")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="should-not-be-used")

    with pytest.raises(CandidateGenerationError, match="H3_COMFYUI_INCOMPATIBLE"):
        await submit_prepared_candidate_generation(
            session, client, prepared, comfyui_root=tmp_path,
        )
    assert client.submit.await_count == 0


@pytest.mark.asyncio
async def test_d_real_h3_missing_file_blocks_submission(session: Session, tmp_path: Path) -> None:
    """The exact scenario that broke 9 pre-existing tests when this guard
    was first added -- now correctly blocking for a REAL comfyui_root
    (this test passes one explicitly), while those 9 tests are unaffected
    because their environment='test' settings never resolve a real root
    at all (see test_resolved_h3_compatibility_root_is_none_in_test_environment
    and the full-suite regression proof)."""
    _clip, prepared = _prepare_start(session, slug="h3-missing-file-guard")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="should-not-be-used")

    with pytest.raises(CandidateGenerationError, match="H3_COMFYUI_INCOMPATIBLE"):
        await submit_prepared_candidate_generation(
            session, client, prepared, comfyui_root=tmp_path,  # no comfy_extras/ at all
        )
    assert client.submit.await_count == 0


@pytest.mark.asyncio
async def test_e_real_h3_no_resolvable_root_blocks_submission(
    session: Session, monkeypatch,
) -> None:
    """A caller that genuinely could not resolve any usable ComfyUI root
    (comfyui_root=None reaching the compatibility check itself, as
    distinct from a caller choosing to skip the check -- see test_f for
    that distinction) must still block a real submission attempt."""
    import h3_studio.production.candidate_generation as candidate_generation_module

    monkeypatch.setattr(
        candidate_generation_module,
        "check_h3_comfyui_compatibility",
        lambda root: check_h3_comfyui_compatibility(None),
    )

    _clip, prepared = _prepare_start(session, slug="h3-no-root-guard")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="should-not-be-used")

    # Passing a real Path here proves the CALLER intended a real check
    # (comfyui_root is not None, so the guard runs) even though the
    # resolver it calls into (patched above) reports MISSING_ROOT.
    with pytest.raises(CandidateGenerationError, match="H3_COMFYUI_INCOMPATIBLE"):
        await submit_prepared_candidate_generation(
            session, client, prepared, comfyui_root=Path("/some/configured/root"),
        )
    assert client.submit.await_count == 0


@pytest.mark.asyncio
async def test_f_test_environment_never_reaches_the_guard(session: Session) -> None:
    """The actual fix for the 9 pre-existing failures: comfyui_root=None
    (what environment == 'test' resolves to) skips the check entirely --
    this is the ONLY place non-H3/planning-only/dev-test paths are
    protected, never a weakened blocking policy."""
    _clip, prepared = _prepare_start(session, slug="h3-test-env-skips-gate")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="prompt-ok")

    submission = await submit_prepared_candidate_generation(session, client, prepared)
    assert submission.prompt_id == "prompt-ok"
    assert client.submit.await_count == 1


def test_f2_settings_resolve_no_root_for_test_environment(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", comfyui_output_root=tmp_path / "output")
    assert settings.resolved_h3_compatibility_root is None


@pytest.mark.asyncio
async def test_g_fallback_root_is_not_treated_as_missing(
    session: Session, tmp_path: Path, monkeypatch,
) -> None:
    """Optional explicit override absent, but the fallback
    (comfyui_output_root.parent) resolves to a real directory that DOES
    have a matching H3 file -- submission proceeds normally, proving the
    fallback path is genuinely usable, not silently MISSING_ROOT."""
    output_root = tmp_path / "comfyui" / "output"
    output_root.mkdir(parents=True)
    content = b"stand-in matching content for fallback root test\n"
    sha = hashlib.sha256(content).hexdigest()
    _write_h3_file(output_root.parent, content)

    import h3_studio.production.candidate_generation as candidate_generation_module

    monkeypatch.setattr(
        candidate_generation_module,
        "check_h3_comfyui_compatibility",
        lambda root: check_h3_comfyui_compatibility(root, expected_sha256=sha),
    )

    settings = AppSettings(
        environment="development", comfyui_output_root=output_root, comfyui_installation_root=None
    )
    assert settings.comfyui_installation_root is None
    resolved_root = settings.resolved_h3_compatibility_root
    assert resolved_root == output_root.resolve().parent

    _clip, prepared = _prepare_start(session, slug="h3-fallback-root-ready")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="prompt-ok")

    submission = await submit_prepared_candidate_generation(
        session, client, prepared, comfyui_root=resolved_root,
    )
    assert submission.prompt_id == "prompt-ok"
    assert client.submit.await_count == 1


@pytest.mark.asyncio
async def test_h_unknown_compatibility_blocks_a_real_submission(
    session: Session, tmp_path: Path, monkeypatch,
) -> None:
    _write_h3_file(tmp_path, b"content")

    import h3_studio.production.candidate_generation as candidate_generation_module

    monkeypatch.setattr(
        candidate_generation_module,
        "check_h3_comfyui_compatibility",
        lambda root: check_h3_comfyui_compatibility(root, expected_sha256=""),
    )

    _clip, prepared = _prepare_start(session, slug="h3-unknown-compat-guard")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="should-not-be-used")

    with pytest.raises(CandidateGenerationError, match="H3_COMFYUI_INCOMPATIBLE"):
        await submit_prepared_candidate_generation(
            session, client, prepared, comfyui_root=tmp_path,
        )
    assert client.submit.await_count == 0


@pytest.mark.asyncio
async def test_compatible_h3_allows_normal_submission_to_proceed(
    session: Session, tmp_path: Path, monkeypatch,
) -> None:
    import h3_studio.production.candidate_generation as candidate_generation_module

    ready_report = H3CompatibilityReport(
        status="READY",
        reason="stand-in READY report for this test",
        checked_relative_path="comfy_extras/nodes_minimax_h3.py",
        expected_sha256="irrelevant-for-this-test",
        observed_sha256="irrelevant-for-this-test",
        checked_at="2026-09-14T00:00:00+00:00",
    )
    monkeypatch.setattr(
        candidate_generation_module, "check_h3_comfyui_compatibility", lambda _root: ready_report,
    )

    _clip, prepared = _prepare_start(session, slug="h3-compatible-guard")
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="prompt-ok")

    submission = await submit_prepared_candidate_generation(
        session, client, prepared, comfyui_root=tmp_path,
    )
    assert submission.prompt_id == "prompt-ok"
    assert client.submit.await_count == 1
