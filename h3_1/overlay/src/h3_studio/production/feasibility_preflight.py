"""LF2-R4T-F15-B: production-feasibility preflight evidence for the real,
manual/H-controlled ``POST /pipeline/episodes/{id}/advance`` path
(``PipelineRun``-based and ``ProductionCommand``-based paths share the same
read-only evidence builder. AUTO/continuous entry uses the same feasibility
report and canonical predecessor semantics before it can claim a command.

Single-authority guarantee: this module invents no runtime arithmetic. It
only calls ``story/feasibility.py::build_episode_production_feasibility_report``
(itself a thin, unmodified wrapper over ``EpisodeRuntimeAllocator``) and
labels the result for operator/harness consumption. The four labels below
are purely descriptive -- never a ``ProductionFailureCode``/``FailureDomain``
value, so a preflight outcome (even ``DETERMINISTICALLY_INFEASIBLE``) can
never pollute Q4 failure-taxonomy metrics.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import Episode
from h3_studio.story.feasibility import (
    CURRENT_BEAT_EXTENSION_CONSTRAINED,
    FEASIBLE,
    FEASIBLE_TIGHT,
    HARD_INFEASIBLE,
    build_episode_production_feasibility_report,
    feasibility_semantic_fingerprint,
    resolve_runtime_geometry,
)

SCHEMA_VERSION = "r4t-f15b-preflight-v1"

SAFE_TO_PLAN = "SAFE_TO_PLAN"
TIGHT_BUT_ALLOWED_TO_PLAN = "TIGHT_BUT_ALLOWED_TO_PLAN"
HUMAN_RUNTIME_DECISION_RECOMMENDED = "HUMAN_RUNTIME_DECISION_RECOMMENDED"
DETERMINISTICALLY_INFEASIBLE = "DETERMINISTICALLY_INFEASIBLE"

_OPERATOR_STATUS_BY_FEASIBILITY_STATUS = {
    FEASIBLE: SAFE_TO_PLAN,
    FEASIBLE_TIGHT: TIGHT_BUT_ALLOWED_TO_PLAN,
    CURRENT_BEAT_EXTENSION_CONSTRAINED: HUMAN_RUNTIME_DECISION_RECOMMENDED,
    HARD_INFEASIBLE: DETERMINISTICALLY_INFEASIBLE,
}

EVIDENCE_KEY = "production_feasibility_preflight"


def _resolve_current_beat_id(episode: Episode, session: Session, settings: Any) -> str | None:
    """Best-effort, read-only. A missing/unauthored hierarchy (no Acts/Scenes/
    Beats yet) is a normal, valid state -- returns None rather than raising,
    since this is evidence-gathering, not a gate on its own. Any other
    resolution failure (e.g. a genuinely corrupt story position) is likewise
    reported as None here -- the caller's own downstream path will surface
    that failure loudly on its own if it is real; this module never lets a
    beat-id resolution problem block or distort the feasibility evidence."""
    if not any(scene.beats for act in episode.acts for scene in act.scenes):
        return None
    if settings is None:
        return None
    try:
        from h3_studio.story.progress import resolve_story_position_for_next_clip

        story = resolve_story_position_for_next_clip(
            episode,
            session=session,
            runtime_first_enabled=resolve_runtime_first_enabled(settings),
        )
    except Exception:
        return None
    return story.beat_id if story is not None else None


def build_preflight_evidence(
    session: Session,
    episode: Episode,
    *,
    pipeline_run_id: uuid.UUID,
    settings: Any = None,
) -> dict[str, Any]:
    """Pure evidence assembly -- issues no writes. Caller decides what to do
    with the result (attach to PipelineRun, raise for HARD_INFEASIBLE,
    etc.)."""

    start, continuation = resolve_runtime_geometry(episode)
    report = build_episode_production_feasibility_report(
        episode,
        start_effective_duration_sec=start,
        continuation_effective_duration_sec=continuation,
    )
    current_beat_id = _resolve_current_beat_id(episode, session, settings)
    current_canonical_clip_id = (
        str(episode.last_canonical_clip_id) if episode.last_canonical_clip_id else None
    )
    semantic_hash = feasibility_semantic_fingerprint(
        report,
        current_beat_id=current_beat_id,
        current_canonical_clip_id=current_canonical_clip_id,
    )
    operator_status = _OPERATOR_STATUS_BY_FEASIBILITY_STATUS[report.feasibility_status]

    return {
        "schema_version": SCHEMA_VERSION,
        "pipeline_run_id": str(pipeline_run_id),
        "episode_id": str(episode.id),
        "current_beat_id": current_beat_id,
        "current_canonical_clip_id": current_canonical_clip_id,
        "operator_status": operator_status,
        "feasibility_status": report.feasibility_status,
        "reasons": list(report.reasons),
        "feasibility_semantic_sha256": semantic_hash,
        "computed_at": datetime.now(UTC).isoformat(),
        "report": report.to_dict(),
    }


def merge_preflight_evidence_into(
    planning_evidence_json: dict[str, Any] | None, preflight_evidence: dict[str, Any]
) -> dict[str, Any]:
    """Additive merge -- never a wholesale replace. Any later code that
    reassigns ``PipelineRun.planning_evidence_json`` wholesale must route the
    new value through this function first to avoid silently dropping
    preflight evidence written earlier in the same attempt."""
    merged = dict(planning_evidence_json or {})
    merged[EVIDENCE_KEY] = preflight_evidence
    return merged


def build_auto_preflight_evidence(
    session: Session,
    episode: Episode,
    *,
    settings: Any = None,
) -> dict[str, Any]:
    """Build the same feasibility evidence used by the manual pipeline gate.

    This is intentionally read-only and has no command/candidate side effect.
    AUTO may proceed only for a positively feasible episode; a constrained or
    hard-infeasible runtime requires the human-controlled path.
    """
    start, continuation = resolve_runtime_geometry(episode)
    report = build_episode_production_feasibility_report(
        episode,
        start_effective_duration_sec=start,
        continuation_effective_duration_sec=continuation,
    )
    current_beat_id = _resolve_current_beat_id(episode, session, settings)
    current_canonical_clip_id = (
        str(episode.last_canonical_clip_id) if episode.last_canonical_clip_id else None
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "episode_id": str(episode.id),
        "current_beat_id": current_beat_id,
        "current_canonical_clip_id": current_canonical_clip_id,
        "feasibility_status": report.feasibility_status,
        "operator_status": _OPERATOR_STATUS_BY_FEASIBILITY_STATUS[report.feasibility_status],
        "reasons": list(report.reasons),
        "report": report.to_dict(),
    }


__all__ = [
    "DETERMINISTICALLY_INFEASIBLE",
    "EVIDENCE_KEY",
    "HUMAN_RUNTIME_DECISION_RECOMMENDED",
    "SAFE_TO_PLAN",
    "SCHEMA_VERSION",
    "TIGHT_BUT_ALLOWED_TO_PLAN",
    "build_auto_preflight_evidence",
    "build_preflight_evidence",
    "merge_preflight_evidence_into",
]
