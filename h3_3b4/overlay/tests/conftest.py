from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

# Production service settings live in backend/.env. Tests must not start the
# production render worker merely because pytest runs from that directory.
os.environ.setdefault("H3_STUDIO_RENDER_WORKER_ENABLED", "false")
# Hermetic LLM: the workstation runs a persistent production Qwen on 127.0.0.1:8080. Tests that fall back to the default
# AppSettings endpoint would otherwise issue real (slow, reasoning-model) requests to it. Port 9 (discard) refuses connections.
os.environ["H3_STUDIO_LLM_BASE_URL"] = "http://127.0.0.1:9/v1"

import pytest
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.session import create_database_engine, create_session_factory


@pytest.fixture
def settings(tmp_path: Path) -> AppSettings:
    return AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="project.db",
    )


@pytest.fixture
def session(settings: AppSettings) -> Iterator[Session]:
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as database_session:
        yield database_session
    engine.dispose()


@pytest.fixture(autouse=True)
def _mock_workflow_injector_runtime_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T2-H0C: production contract evaluation is now unconditional -- every
    real `prepare_candidate_generation` call resolves runtime geometry via
    `resolve_workflow_runtime_geometry(injector.registry.get(...), injector.loader)`.
    Unit tests across the suite build a `Mock(spec=WorkflowInjector)` (never a
    real ComfyUI template graph), so that real resolver cannot succeed for
    them -- it would either raise an exception the calling `except
    (AttributeError, ValueError)` doesn't catch, or (if it happened to) leave
    RUNTIME_BUDGET permanently BLOCKing regardless of any contract data a
    test supplies. This shared, autouse patch gives every Mock-backed
    injector a legitimate, valid `WorkflowRuntimeGeometry` so contract
    evaluation exercises its real strict-mode logic instead of being
    permanently blocked by an artifact of mocking -- it is not a contract
    bypass, and it never touches the real (non-mocked)
    `resolve_workflow_runtime_geometry`/`WorkflowInjector` production path
    used by qualification/production code."""

    from unittest.mock import Mock

    from h3_studio.workflows import projection as projection_module

    real_resolve = projection_module.resolve_workflow_runtime_geometry

    def _stub_resolve_workflow_runtime_geometry(manifest: object, loader: object) -> object:
        if isinstance(manifest, Mock) or isinstance(loader, Mock):
            profile_key = getattr(manifest, "profile_key", None)
            return projection_module.WorkflowRuntimeGeometry(
                profile_key=str(profile_key) if isinstance(profile_key, str) else "mock-profile",
                template_checksum="mock-template-checksum",
                fps=24.0,
                requested_duration_sec=5.0,
                output_frames=120,
                video_context_frames=0,
                audio_context_frames=0,
                effective_new_duration_sec=5.0,
            )
        return real_resolve(manifest, loader)

    monkeypatch.setattr(
        projection_module,
        "resolve_workflow_runtime_geometry",
        _stub_resolve_workflow_runtime_geometry,
    )
