from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from h3_studio.api.router import api_router
from h3_studio.core.config import AppSettings, get_settings
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.runtime.service import RuntimeService
from h3_studio.notification_bots import run_notification_bot_loops
from h3_studio.notification_dispatcher import run_notification_dispatch_loop
from h3_studio.production.autopilot import run_autopilot_loop
from h3_studio.production.candidate_recovery import (
    RecoverySummary,
    recover_active_render_jobs,
)
from h3_studio.production.continuous_production import (
    recover_production_commands,
    run_production_command_loop,
)
from h3_studio.production.pipeline_authority import recover_stale_pipeline_runs
from h3_studio.production.render_loop import run_render_worker_loop

StartupRecoveryRunner = Callable[[FastAPI], Awaitable[RecoverySummary]]


async def _default_startup_recovery(
    application: FastAPI,
) -> RecoverySummary:
    """Run crash recovery against the configured ComfyUI backend."""

    settings: AppSettings = application.state.settings
    session_factory = application.state.session_factory

    async with ComfyUIClient(
        settings.comfyui_base_url,
        timeout_sec=settings.comfyui_timeout_sec,
    ) as client:
        with session_factory() as session:
            return await recover_active_render_jobs(
                session,
                client,
            )


def create_app(
    settings: AppSettings | None = None,
    *,
    startup_recovery: StartupRecoveryRunner | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    engine = create_database_engine(resolved_settings)
    session_factory = create_session_factory(engine)
    recovery_runner = startup_recovery or _default_startup_recovery

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.startup_recovery_summary = await recovery_runner(application)
        with session_factory() as recovery_session:
            application.state.recovered_production_commands = recover_production_commands(
                recovery_session
            )
            application.state.recovered_pipeline_runs = recover_stale_pipeline_runs(
                recovery_session
            )
        notification_stop_event = asyncio.Event()
        notification_task = None
        bot_task = None
        production_command_task = None
        autopilot_task = None
        channels_configured = resolved_settings.environment != "test" and (
            (
                resolved_settings.telegram_enabled
                and bool(resolved_settings.telegram_bot_token)
                and bool(resolved_settings.telegram_allowed_chat_ids)
            )
            or (
                resolved_settings.discord_enabled
                and bool(resolved_settings.discord_application_id)
                and bool(resolved_settings.discord_bot_token)
                and bool(resolved_settings.discord_guild_id)
                and bool(resolved_settings.discord_channel_id)
                and bool(
                    resolved_settings.discord_allowed_user_ids
                    or resolved_settings.discord_allowed_role_ids
                )
            )
            or (
                resolved_settings.mobile_notifications_enabled
                and bool(resolved_settings.mobile_ntfy_topic)
            )
        )
        if channels_configured:
            notification_task = asyncio.create_task(
                run_notification_dispatch_loop(
                    session_factory, resolved_settings, notification_stop_event
                )
            )
            bot_task = asyncio.create_task(
                run_notification_bot_loops(resolved_settings, notification_stop_event)
            )
        if resolved_settings.environment != "test":
            # LF2-R4T-F14-B3-4V: this loop eventually reaches
            # RuntimeService.switch()/start_llm_process() for real (via
            # auto_prepare_next_candidate) once a durable ProductionCommand
            # becomes eligible. Running it unconditionally -- including for
            # every disposable per-test app -- created a real race: under
            # suite-wide load, the loop could claim a just-created command
            # and start a genuine llama-server before a test's own teardown
            # observed notification_stop_event, orphaning a real subprocess.
            # No test asserts on auto_next_status/auto_run_id or otherwise
            # depends on this loop actually executing within the test
            # process (see test_lf2_r4t_f9_contracts.py's own note that only
            # the durable row, not the poller running it, is pinned), so
            # gating it out of "test" is safe and matches autopilot_task's
            # existing precedent below.
            production_command_task = asyncio.create_task(
                run_production_command_loop(
                    type("ProductionRequest", (), {"app": application})(),
                    notification_stop_event,
                )
            )
            autopilot_task = asyncio.create_task(
                run_autopilot_loop(
                    type("ProductionRequest", (), {"app": application})(),
                    notification_stop_event,
                )
            )
        if not resolved_settings.render_worker_enabled:
            try:
                yield
            finally:
                notification_stop_event.set()
                if notification_task is not None:
                    await notification_task
                if bot_task is not None:
                    await bot_task
                if production_command_task is not None:
                    await production_command_task
                if autopilot_task is not None:
                    await autopilot_task
            return

        stop_event = asyncio.Event()
        application.state.render_worker_stop_event = stop_event
        async with ComfyUIClient(
            resolved_settings.comfyui_base_url,
            timeout_sec=resolved_settings.comfyui_timeout_sec,
        ) as client:
            worker_task = asyncio.create_task(
                run_render_worker_loop(
                    session_factory,
                    client,
                    interval_sec=resolved_settings.render_worker_interval_sec,
                    sync_limit=resolved_settings.render_worker_sync_limit,
                    stop_event=stop_event,
                    gpu_lease_path=resolved_settings.gpu_lease_path,
                    output_root=resolved_settings.resolved_comfyui_output_root,
                    evidence_root=resolved_settings.resolved_project_root / "candidate_evidence",
                    release_comfyui_memory_after_render=(
                        resolved_settings.release_comfyui_memory_after_render
                    ),
                    comfyui_root=resolved_settings.resolved_h3_compatibility_root,
                )
            )
            application.state.render_worker_task = worker_task
            try:
                yield
            finally:
                stop_event.set()
                await worker_task
                notification_stop_event.set()
                if notification_task is not None:
                    await notification_task
                if bot_task is not None:
                    await bot_task
                if production_command_task is not None:
                    await production_command_task
                if autopilot_task is not None:
                    await autopilot_task

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        docs_url="/docs" if resolved_settings.environment != "production" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.runtime_service = RuntimeService(
        resolved_settings, session_factory=session_factory
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_allowed_origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(api_router)
    return application


app = create_app()
