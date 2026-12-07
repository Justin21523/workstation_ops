# backend/src/h3_studio/api/router.py
from fastapi import APIRouter

from h3_studio.api.routes.application_settings import router as application_settings_router
from h3_studio.api.routes.assembly import router as assembly_router
from h3_studio.api.routes.audit import router as audit_router
from h3_studio.api.routes.autopilot import router as autopilot_router
from h3_studio.api.routes.backends import router as backends_router
from h3_studio.api.routes.events import router as events_router
from h3_studio.api.routes.health import router as health_router
from h3_studio.api.routes.models import router as models_router
from h3_studio.api.routes.notifications import router as notifications_router
from h3_studio.api.routes.observability import router as observability_router
from h3_studio.api.routes.operations import router as operations_router
from h3_studio.api.routes.overrides import router as overrides_router
from h3_studio.api.routes.pipeline import router as pipeline_router
from h3_studio.api.routes.planned_clips import router as planned_clips_router
from h3_studio.api.routes.planning import router as planning_router
from h3_studio.api.routes.prompt_v3 import router as prompt_v3_router
from h3_studio.api.routes.quality import router as quality_router
from h3_studio.api.routes.recovery import router as recovery_router
from h3_studio.api.routes.reference_authority import router as reference_authority_router
from h3_studio.api.routes.references import router as references_router
from h3_studio.api.routes.review import router as review_router
from h3_studio.api.routes.review_actions import router as review_actions_router
from h3_studio.api.routes.review_media import router as review_media_router
from h3_studio.api.routes.review_render import router as review_render_router
from h3_studio.api.routes.review_retry import router as review_retry_router
from h3_studio.api.routes.runtime import router as runtime_router
from h3_studio.api.routes.story import router as story_router
from h3_studio.api.routes.story_authoring import router as story_authoring_router
from h3_studio.api.routes.studio import router as studio_router
from h3_studio.api.routes.workflows import router as workflows_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(backends_router)
api_router.include_router(operations_router)
api_router.include_router(assembly_router)
api_router.include_router(application_settings_router)
api_router.include_router(autopilot_router)
api_router.include_router(audit_router)
api_router.include_router(events_router)
api_router.include_router(review_router)
api_router.include_router(review_actions_router)
api_router.include_router(review_retry_router)
api_router.include_router(runtime_router)
api_router.include_router(references_router)
api_router.include_router(reference_authority_router)
api_router.include_router(notifications_router)
api_router.include_router(observability_router)
api_router.include_router(models_router)
api_router.include_router(recovery_router)
api_router.include_router(overrides_router)
api_router.include_router(review_render_router)
api_router.include_router(review_media_router)
api_router.include_router(planning_router)
api_router.include_router(pipeline_router)
api_router.include_router(planned_clips_router)
api_router.include_router(quality_router)
api_router.include_router(story_router)
api_router.include_router(story_authoring_router)
api_router.include_router(studio_router)
api_router.include_router(workflows_router)
api_router.include_router(prompt_v3_router)
