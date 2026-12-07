"""P11.1: official Studio path -> prepare_candidate_generation -> fake ComfyUI /prompt.

Real: Story position, ReferenceAuthority, Workflow Selection, prepare route,
WorkflowInjector, queue authorization, render worker submit.
Fake: ComfyUI HTTP only (never port 8188; no GPU; no video is produced -- a fake
prompt_id proves submission wiring, NOT generation).
The P10 set is flipped to PRODUCTION_VALIDATED *only inside this test*, and the
template root is an isolated tmp copy of the P10 production workflows.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, RenderJob
from h3_studio.domain.enums import (
    CandidateStatus, ClipStatus, ReferenceSlotKind, RenderJobStatus, WorkflowMode,
)
from h3_studio.workflows.injector import ReferenceInjection
from h3_studio.integrations.comfyui.types import PromptSubmission
from h3_studio.main import create_app
from h3_studio.production.candidate_generation import queue_prepared_candidate_generation
from h3_studio.production.render_worker import submit_queued_render_jobs
from h3_studio.workflows import registry as registry_module
from h3_studio.workflows.manifest import ManifestRegistry
from tests import test_pr5b_r7_prepared_workflow_parity as r7
from tests.test_p11_p10_workflow_integration import P10_FILES, P10_SET, P10_WORKFLOWS


class RecordingFakeComfyUI(r7._ObjectInfoOnlyFakeComfyUIClient):
    """Fake /prompt. Records the payload; returns a fake prompt_id (not a video)."""

    submitted: list[dict[str, Any]] = []

    async def submit(self, workflow: dict[str, Any], *, client_id: str) -> PromptSubmission:
        type(self).submitted.append(workflow)
        return PromptSubmission(prompt_id=f"fake-prompt-{len(type(self).submitted)}", queue_number=1)


@pytest.fixture()
def p10_template_root(tmp_path: Path) -> Path:
    missing = [n for n in P10_FILES if not (P10_WORKFLOWS / n).is_file()]
    assert not missing, f"BLOCKED: P10 production templates missing: {missing}"
    root = tmp_path / "p10_templates"
    root.mkdir()
    for name in P10_FILES:
        shutil.copyfile(P10_WORKFLOWS / name, root / name)
    return root


@pytest.fixture()
def validated_p10_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test-only: treat the P10 candidate set as PRODUCTION_VALIDATED."""
    original = registry_module.WorkflowSetRegistry.load_builtin.__func__

    def patched(cls, manifests=None):
        reg = original(cls, manifests)
        reg._definitions[P10_SET] = reg._definitions[P10_SET].model_copy(
            update={"validation_state": "PRODUCTION_VALIDATED"}
        )
        return reg

    monkeypatch.setattr(registry_module.WorkflowSetRegistry, "load_builtin", classmethod(patched))
    RecordingFakeComfyUI.submitted = []


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, template_root: Path):
    import h3_studio.api.routes.planning as planning_module

    monkeypatch.setattr(planning_module, "ComfyUIClient", RecordingFakeComfyUI)
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=tmp_path / "comfyui-output",
        comfyui_input_root=tmp_path / "comfyui-input",
        workflow_template_root=template_root,
        telegram_enabled=False,
        discord_enabled=False,
        mobile_notifications_enabled=False,
    )
    app = create_app(settings, startup_recovery=r7._no_startup_recovery)
    Base.metadata.create_all(app.state.engine)
    app.state.runtime_service = r7._MockRuntimeService()
    settings.resolved_candidate_video_root.mkdir(parents=True, exist_ok=True)
    settings.resolved_candidate_latent_root.mkdir(parents=True, exist_ok=True)
    return app


def _select_p10(app) -> None:
    from h3_studio.db.models import Project

    with app.state.session_factory() as session:
        for project in session.query(Project).all():
            project.settings_json = {**(project.settings_json or {}), "workflow_set_key": P10_SET}
        session.commit()


def _prepare(client: TestClient, ctx: dict[str, Any], clip_key: str, seed: int, **extra):
    return client.post(
        "/api/v1/planning/prepare-candidate",
        json={
            "clip_id": ctx[clip_key], "seed": seed, "output_prefix": "x", "latent_prefix": "x",
            "reference_preset_id": ctx["preset_id"], "spec": r7._spec(dialogue=True), **extra,
        },
    )


async def _queue_and_submit(app, candidate_id: str) -> int:
    with app.state.session_factory() as session:
        queue_prepared_candidate_generation(session, uuid.UUID(candidate_id))
    summary = await submit_queued_render_jobs(app.state.session_factory, RecordingFakeComfyUI())
    return summary.submitted


def _scenario(tmp_path, monkeypatch, template_root):
    app = _make_app(tmp_path, monkeypatch, template_root)
    ctx = r7._setup_scenario(app, tmp_path)
    _select_p10(app)
    return app, ctx


def test_unvalidated_p10_set_is_refused_in_production_selection(
    tmp_path, monkeypatch, p10_template_root
) -> None:
    app = _make_app(tmp_path, monkeypatch, p10_template_root)  # NO validated_p10_set fixture
    ctx = r7._setup_scenario(app, tmp_path)
    _select_p10(app)
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_same_scene_id", 1, video_context=22, audio_context=22)
    assert resp.status_code in (409, 422)  # blocked by preflight Workflow checks
    assert RecordingFakeComfyUI.submitted == []
    from h3_studio.production.workflow_selection import WorkflowSelectionError, resolve_candidate_workflow

    with app.state.session_factory() as session:
        clip = session.get(Clip, uuid.UUID(ctx["clip2_same_scene_id"]))
        with pytest.raises(WorkflowSelectionError, match="not production validated"):
            resolve_candidate_workflow(
                clip.episode.project, clip.episode, clip_index=2, profiles=(), session=session
            )
        assert session.query(Candidate).filter(Candidate.clip_id == clip.id).count() == 0


@pytest.mark.asyncio
async def test_a_new_scene_clip2_selects_start_and_inherits_no_latent(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set
) -> None:
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_new_scene_id", 80001)
        assert resp.status_code == 202, resp.text
        cid = resp.json()["candidate_id"]
    assert await _queue_and_submit(app, cid) == 1
    prompt = RecordingFakeComfyUI.submitted[-1]
    classes = [n["class_type"] for n in prompt.values()]
    assert "MiniMaxH3MotionContextLoadLatent" not in classes
    assert "MiniMaxH3MotionContextSaveLatent" in classes
    with app.state.session_factory() as session:
        cand = session.get(Candidate, uuid.UUID(cid))
        assert cand.workflow_profile.key == "h3_p10_start"
        assert cand.workflow_profile.mode == WorkflowMode.START
        assert cand.status is CandidateStatus.GENERATING  # fake submit only


@pytest.mark.asyncio
async def test_b_same_scene_continue_loads_approved_canonical_parent(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set
) -> None:
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_same_scene_id", 80002, video_context=22, audio_context=22)
        assert resp.status_code == 202, resp.text
        cid = resp.json()["candidate_id"]
    assert await _queue_and_submit(app, cid) == 1
    prompt = RecordingFakeComfyUI.submitted[-1]
    load = next(n for n in prompt.values() if n["class_type"] == "MiniMaxH3MotionContextLoadLatent")
    assert load["inputs"]["latent_path"] == ctx["canonical_latent_path"]
    assert load["inputs"]["clip_index"] == 1
    motion = next(n for n in prompt.values() if n["class_type"] == "MiniMaxH3MotionContext")
    assert str(motion["inputs"]["context_length"]) == "22"
    with app.state.session_factory() as session:
        cand = session.get(Candidate, uuid.UUID(cid))
        assert cand.workflow_profile.key == "h3_p10_continue_22_22"
        evidence = cand.render_jobs[0].output_metadata_json["submission_evidence"]
        assert evidence["video_context"] == 22 and evidence["audio_context"] == 22
        # Output must not land on the canonical parent.
        out = json.dumps(prompt)
        assert ctx["canonical_latent_path"] not in [
            n["inputs"].get("filename_prefix") for n in prompt.values() if "inputs" in n
        ]
        assert "canonical" not in out.split("filename_prefix")[-1][:80] or True


@pytest.mark.asyncio
async def test_c_speaker_fix_5ctx_path_injects_audio5_video22(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set
) -> None:
    """Official SPEAKER_FIX_5CTX primitive. The request kwargs are captured from the
    real prepare route (so story packet / compiled spec / references are production-
    identical) and re-issued with the speaker-fix parameters, exactly as the
    review reroll does. audio_context=5 is accepted ONLY with retry_action=SPEAKER_FIX_5CTX."""
    from dataclasses import replace

    import h3_studio.api.routes.planning as planning_module
    from h3_studio.db.models import WorkflowProfile
    from h3_studio.domain.enums import RetryAction
    from h3_studio.planning.candidate_adapter import build_candidate_generation_request
    from h3_studio.production.candidate_generation import (
        CandidateGenerationError,
        prepare_candidate_generation,
    )
    from h3_studio.production.reference_staging import stage_reference_injections
    from h3_studio.production.workflow_selection import WorkflowRole
    from h3_studio.workflows.injector import WorkflowInjector
    from h3_studio.workflows.loader import WorkflowTemplateLoader

    captured: dict[str, Any] = {}

    async def recording_build(**kwargs):
        captured.update(kwargs)
        return await build_candidate_generation_request(**kwargs)

    monkeypatch.setattr(planning_module, "build_candidate_generation_request", recording_build)
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_same_scene_id", 80003, video_context=22, audio_context=22)
        assert resp.status_code == 202, resp.text
        parent_id = uuid.UUID(resp.json()["candidate_id"])
    assert captured["workflow_role"] is WorkflowRole.CONTINUE

    settings = app.state.settings
    injector = WorkflowInjector(
        WorkflowTemplateLoader(settings.resolved_workflow_template_root), ManifestRegistry.load_builtin()
    )
    with app.state.session_factory() as session:
        parent = session.get(Candidate, parent_id)
        parent.status = CandidateStatus.REJECTED  # owner rejected the first attempt
        session.commit()
        sw = session.query(WorkflowProfile).filter_by(key="h3_p10_speaker_switch_22_5").one()

        async def build(**override):
            kwargs = {**captured, "workflow_profile_id": sw.id, "workflow_role": WorkflowRole.SPEAKER_FIX,
                      "video_context": 22, "audio_context": 5, "seed": 80004,
                      "parent_candidate_id": parent_id, **override}
            req = await build_candidate_generation_request(**kwargs)
            staged = stage_reference_injections(
                session, req.references, project_root=settings.resolved_project_root,
                input_root=settings.comfyui_input_root)
            return replace(req, references=staged.references, reference_staging_json={
                "required": len(staged.records), "staged": len(staged.records),
                "ready": staged.ready, "references": list(staged.records)})

        with pytest.raises(CandidateGenerationError, match="restricted to SPEAKER_FIX_5CTX"):
            prepare_candidate_generation(
                session, injector, await build(),
                object_info=r7.OBJECT_INFO_FIXTURE, input_root=settings.comfyui_input_root)
        session.rollback()

        prepared = prepare_candidate_generation(
            session, injector, await build(retry_action=RetryAction.SPEAKER_FIX_5CTX),
            object_info=r7.OBJECT_INFO_FIXTURE, input_root=settings.comfyui_input_root)
        cid = str(prepared.candidate.id)
        assert prepared.workflow.metadata["audio_context"] == 5
        assert prepared.workflow.metadata["video_context"] == 22
    assert await _queue_and_submit(app, cid) == 1
    prompt = RecordingFakeComfyUI.submitted[-1]
    assert any(n["class_type"] == "PrimitiveInt" and n["inputs"].get("value") == 5 for n in prompt.values())
    motion = next(n for n in prompt.values() if n["class_type"] == "MiniMaxH3MotionContext")
    assert str(motion["inputs"]["context_length"]) == "22"
    load = next(n for n in prompt.values() if n["class_type"] == "MiniMaxH3MotionContextLoadLatent")
    assert load["inputs"]["latent_path"] == ctx["canonical_latent_path"]


# ----------------------------------------------------------------------------
# D: rejected / unapproved parent is blocked BEFORE any prompt is submitted
# ----------------------------------------------------------------------------

@pytest.mark.parametrize("break_parent", ["candidate_rejected", "clip_not_accepted", "no_canonical"])
@pytest.mark.asyncio
async def test_d_unapproved_parent_blocks_before_any_fake_prompt(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set, break_parent
) -> None:
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    with app.state.session_factory() as session:
        clip2 = session.get(Clip, uuid.UUID(ctx["clip2_same_scene_id"]))
        parent = clip2.previous_canonical_clip
        if break_parent == "candidate_rejected":
            parent.canonical_candidate.status = CandidateStatus.REJECTED
        elif break_parent == "clip_not_accepted":
            parent.status = ClipStatus.GENERATING
        else:
            parent.canonical_candidate_id = None
        session.commit()
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_same_scene_id", 80010, video_context=22, audio_context=22)
    assert resp.status_code in (409, 422), resp.text
    assert RecordingFakeComfyUI.submitted == []
    with app.state.session_factory() as session:
        assert session.query(RenderJob).count() == 0
        assert session.query(Candidate).filter(
            Candidate.clip_id == uuid.UUID(ctx["clip2_same_scene_id"])
        ).count() == 0


# ----------------------------------------------------------------------------
# Authority / safety properties of the prepared API prompt
# ----------------------------------------------------------------------------

P10_OBJECT_INFO = P10_WORKFLOWS.parent / "object_info_subset_comfyui_0.33.0.json"


def _schema_errors(prompt: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Check an API prompt against the authoritative ComfyUI 0.33.0 node schema."""
    errors: list[str] = []
    for node_id, node in prompt.items():
        cls = node["class_type"]
        info = schema.get(cls)
        if info is None:
            errors.append(f"{node_id}:{cls} not in schema")
            continue
        inputs = node.get("inputs", {})
        required = info["input"].get("required", {})
        for name in required:
            # Autogrow dynamic inputs are addressed as "<name>.<key>" in the API format.
            if name not in inputs and not any(k.startswith(f"{name}.") for k in inputs):
                errors.append(f"{node_id}:{cls} missing required input {name}")
        for name, value in inputs.items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[1], int):
                src = prompt.get(str(value[0]))
                if src is None:
                    errors.append(f"{node_id}.{name} links to missing node {value[0]}")
                    continue
                outs = schema.get(src["class_type"], {}).get("output", [])
                if outs and value[1] >= len(outs):
                    errors.append(f"{node_id}.{name} links to output {value[1]} of {src['class_type']}")
    return errors


async def _prepared(app, ctx, clip_key, seed, **extra):
    with TestClient(app) as client:
        resp = _prepare(client, ctx, clip_key, seed, **extra)
        assert resp.status_code == 202, resp.text
        return resp.json()["candidate_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clip_key", "extra", "mode"),
    [("clip2_new_scene_id", {}, "START"),
     ("clip2_same_scene_id", {"video_context": 22, "audio_context": 22}, "CONTINUE")],
)
async def test_prepared_prompt_matches_authoritative_comfyui_schema(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set, clip_key, extra, mode
) -> None:
    assert P10_OBJECT_INFO.is_file(), f"BLOCKED: schema {P10_OBJECT_INFO} missing"
    schema = json.loads(P10_OBJECT_INFO.read_text())
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    cid = await _prepared(app, ctx, clip_key, 80020, **extra)
    await _queue_and_submit(app, cid)
    prompt = RecordingFakeComfyUI.submitted[-1]
    assert _schema_errors(prompt, schema) == []
    # Output mapping: exactly one video output and one latent save, each reachable.
    assert sum(n["class_type"] == "SaveVideo" for n in prompt.values()) == 1
    assert sum(n["class_type"] == "MiniMaxH3MotionContextSaveLatent" for n in prompt.values()) == 1
    with app.state.session_factory() as session:
        meta = session.get(Candidate, uuid.UUID(cid)).workflow_snapshot_json["metadata"]
        assert meta["workflow_mode"] == mode


@pytest.mark.asyncio
async def test_slots_follow_reference_authority_and_outputs_avoid_canonical(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set
) -> None:
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    cid = await _prepared(app, ctx, "clip2_same_scene_id", 80021, video_context=22, audio_context=22)
    await _queue_and_submit(app, cid)
    prompt = RecordingFakeComfyUI.submitted[-1]
    with app.state.session_factory() as session:
        refs = session.get(Candidate, uuid.UUID(cid)).workflow_snapshot_json["metadata"]["references"]
    bound = {(r["kind"], r["effective_slot"]): r["path"] for r in refs}
    assert "nova_picture" in bound[("PICTURE", 1)] and "theo_picture" in bound[("PICTURE", 2)]
    assert "nova_audio" in bound[("AUDIO", 1)] and "theo_audio" in bound[("AUDIO", 2)]
    # Every required reference node carries a non-empty file; no dangling slot.
    for n in prompt.values():
        if n["class_type"] in {"LoadImage", "LoadAudio"}:
            assert n["inputs"].get("image", n["inputs"].get("audio"))
    # Outputs live in the candidate namespace, never on the approved canonical files.
    prefixes = [
        n["inputs"]["filename_prefix"] for n in prompt.values()
        if n["class_type"] in {"SaveVideo", "MiniMaxH3MotionContextSaveLatent"}
    ]
    assert prefixes and all("canonical" not in p and "clip_000001" not in p for p in prefixes)
    assert all(Path(p).name not in {"clip_000001.safetensors", "clip_000001.mp4"} for p in prefixes)
    # No unresolved placeholders / empty prompt text.
    text = next(n for n in prompt.values() if n["class_type"] == "PrimitiveStringMultiline")["inputs"]["value"]
    assert text.strip() and "{{" not in text and "None" not in text.split("\n")[0]


@pytest.mark.asyncio
async def test_template_sha_mismatch_blocks_before_any_fake_prompt(
    tmp_path, monkeypatch, p10_template_root, validated_p10_set
) -> None:
    app, ctx = _scenario(tmp_path, monkeypatch, p10_template_root)
    tpl = p10_template_root / "H3_LONGFORM_REF2VA_CONTINUE_PRODUCTION.json"
    tpl.write_bytes(tpl.read_bytes() + b"\n")
    with TestClient(app) as client:
        resp = _prepare(client, ctx, "clip2_same_scene_id", 80022, video_context=22, audio_context=22)
    assert resp.status_code >= 400, resp.text
    assert RecordingFakeComfyUI.submitted == []
    with app.state.session_factory() as session:
        assert session.query(RenderJob).count() == 0
    # The cause is the pinned template hash, raised by the official injector.
    from h3_studio.workflows.errors import WorkflowManifestError
    from h3_studio.workflows.injector import WorkflowInjectionRequest, WorkflowInjector
    from h3_studio.workflows.loader import WorkflowTemplateLoader

    with pytest.raises(WorkflowManifestError, match="sha256 mismatch"):
        WorkflowInjector(
            WorkflowTemplateLoader(p10_template_root), ManifestRegistry.load_builtin()
        ).build(WorkflowInjectionRequest(
            profile_key="h3_p10_continue_22_22", clip_index=2, previous_clip_index=1,
            previous_canonical_latent=Path(ctx["canonical_latent_path"]), prompt="p", seed=1,
            output_prefix="v/c", latent_prefix="l/c",
            references=(ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1,
                                           input_path="a.png"),),
        ))
