"""Single read-only story execution authority used by all consumers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import BeatExecutionScheduleRecord, Episode
from h3_studio.story.pacing_authority import (
    BeatExecutionPlan,
    active_continuation_obligation_for_beat,
    approved_actual_events,
    build_beat_execution_plan,
    extend_scheduled_units_for_progress,
)


class RuntimeAuthorityContractViolation(ValueError):
    """LF2-R4T-F14-Q3: raised when a caller asks for runtime-first authority
    but cannot supply the Episode it requires, instead of silently falling
    back to legacy behavior. A caller that genuinely wants the legacy path
    must pass ``runtime_first_enabled=False`` explicitly -- ``episode=None``
    is never itself a legacy-selection mechanism."""


class StoryExecutionAuthority:
    """Resolve pacing from approved evidence, never from planner proposals."""

    @staticmethod
    def beat_plan(
        beat: Any,
        clips: Iterable[Any],
        *,
        session: Session | None = None,
        episode: Episode | None = None,
        runtime_first_enabled: bool,
    ) -> BeatExecutionPlan:
        accepted = [
            clip
            for clip in clips
            if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
            and str(getattr(clip, "beat_id", "")) == str(beat.id)
        ]
        actual_exit = any(
            isinstance(getattr(clip, "actual_ending_state_json", None), dict)
            and clip.actual_ending_state_json.get("exit_condition_met") is True
            for clip in accepted
        )
        plan = build_beat_execution_plan(
            beat,
            accepted_clip_count=len(accepted),
            actual_events=approved_actual_events(accepted, beat.id),
            actual_exit_condition_met=actual_exit,
        )
        # LF2-R4T-F14-C2: legacy `plan` above remains the EVIDENCE source
        # (required-event/exit-condition resolution, scheduled_units) --
        # runtime-first authority, when enabled and an Episode is
        # available, is the sole PACING DECISION authority: it may only
        # override exit_eligible/status/codes, never the evidence fields.
        #
        # LF2-R4T-F14-Q3: a caller that explicitly asked for runtime-first
        # (`runtime_first_enabled=True`) but omitted `episode` no longer
        # silently downgrades to legacy -- that was the review.py rollback-
        # coverage gap (always legacy regardless of the central flag,
        # because `episode` happened to be omitted). Fail loudly instead;
        # a caller that genuinely wants legacy behavior must say so with
        # `runtime_first_enabled=False`.
        if runtime_first_enabled and episode is None:
            raise RuntimeAuthorityContractViolation(
                "RUNTIME_FIRST_WITHOUT_EPISODE: runtime_first_enabled=True requires "
                "episode= to be supplied -- pass the real Episode, or pass "
                "runtime_first_enabled=False if this call site is intentionally "
                "legacy-only."
            )
        if episode is not None and runtime_first_enabled:
            plan = StoryExecutionAuthority._apply_runtime_first_authority(
                plan, episode, beat, session=session
            )
        if session is None:
            return plan
        persisted = session.scalar(
            select(BeatExecutionScheduleRecord)
            .where(
                BeatExecutionScheduleRecord.beat_id == beat.id,
                BeatExecutionScheduleRecord.is_active.is_(True),
            )
            .order_by(BeatExecutionScheduleRecord.created_at.desc())
        )
        if persisted is None:
            return plan
        raw_units = (persisted.schedule_json or {}).get("units")
        if not isinstance(raw_units, list) or not raw_units:
            return plan
        units = tuple(item for item in raw_units if isinstance(item, dict))
        if not units:
            return plan
        # LF2-R4T-F14-D1R: the persisted schedule is frozen at first
        # creation for unit-id stability, but must not silently clamp a
        # legitimate continuation-driven ordinal back onto its last
        # (already-completed) frozen unit -- extend to match current
        # approved progress exactly, same rule as the fresh-plan path.
        units = extend_scheduled_units_for_progress(
            units,
            beat_id=str(beat.id),
            schedule_version=persisted.schedule_version,
            required_length=plan.accepted_clip_count + 1,
        )
        ordinal = min(plan.accepted_clip_count + 1, len(units))
        # The persisted schedule's unit identity/role is stable, but its
        # original event allocation is not authoritative after an approved
        # event is observed out of order.  build_beat_execution_plan has
        # already reflowed the remaining events; carry that reflow onto the
        # current persisted unit so current_scheduled_unit and the flattened
        # allowed_event_ids_this_clip cannot contradict one another.
        current = dict(units[ordinal - 1])
        current["allowed_event_ids"] = list(plan.allowed_event_ids_this_clip)
        current["reserved_future_event_ids"] = list(plan.reserved_event_ids_for_future_clips)
        return replace(
            plan,
            schedule_version=persisted.schedule_version,
            scheduled_units=units,
            current_scheduled_unit=current,
            remaining_scheduled_units=units[ordinal:],
            dramatic_unit=str(current.get("dramatic_role", plan.dramatic_unit)),
            recently_completed_unit_ids=tuple(
                str(item.get("unit_id")) for item in units[: max(plan.accepted_clip_count, 0)]
            ),
            do_not_repeat_unit_ids=tuple(
                str(item.get("unit_id")) for item in units[: max(plan.accepted_clip_count, 0)]
            ),
        )

    @staticmethod
    def _apply_runtime_first_authority(
        plan: BeatExecutionPlan,
        episode: Episode,
        beat: Any,
        *,
        session: Session | None,
    ) -> BeatExecutionPlan:
        """LF2-R4T-F14-C2: promote runtime-first pacing from shadow (C1) to
        LIVE authority. Reuses evaluate_shadow_runtime_authority (C1's pure
        deterministic logic, unmodified) rather than a second decision
        implementation. Only exit_eligible/status/codes are overridden --
        every other field on `plan` (required_events_*, scheduled_units,
        etc.) is evidence carried through unchanged, per the
        evidence-source-vs-pacing-authority separation."""
        from h3_studio.story.shadow_runtime_authority import evaluate_shadow_runtime_authority

        geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
        start_sec = float(geometry.get("start_effective_duration_sec", 5.166667))
        continuation_sec = float(geometry.get("continuation_effective_duration_sec", 4.25))
        total_accepted_in_episode = sum(
            1
            for clip in getattr(episode, "clips", ())
            if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
        )
        workflow_role: Literal["START", "CONTINUE"] = (
            "START" if total_accepted_in_episode == 0 else "CONTINUE"
        )

        decision = evaluate_shadow_runtime_authority(
            episode,
            beat,
            live_plan=plan,
            workflow_role=workflow_role,
            start_effective_duration_sec=start_sec,
            continuation_effective_duration_sec=continuation_sec,
            planning_step_clip_index=plan.accepted_clip_count + 1,
            session=session,
        )

        # sec.13: an existing ACTIVE DialogueContinuationPlanRecord for this
        # Beat blocks normal EXIT. LF2-R4T-F14-Q3: this reuses the ONE
        # shared query (pacing_authority.active_continuation_obligation_for_beat)
        # that BeatRuntimeEnvelope's continuation_obligation_pending also
        # consumes -- never two independent implementations of the same
        # question.
        active_continuation_blocks_exit = active_continuation_obligation_for_beat(session, beat.id)

        recommendation = decision.recommendation
        if recommendation == "EXIT_ELIGIBLE" and active_continuation_blocks_exit:
            exit_eligible, status, code = False, "ACTIVE", "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION"
        elif recommendation == "EXIT_ELIGIBLE":
            exit_eligible, status, code = True, "EXIT_ELIGIBLE", "RUNTIME_FIRST_EXIT_ELIGIBLE"
        elif recommendation == "EXTENSION_NEEDED":
            exit_eligible, status, code = False, "ACTIVE", "RUNTIME_FIRST_EXTENSION_NEEDED"
        elif recommendation == "EPISODE_RUNTIME_INFEASIBLE":
            exit_eligible, status, code = False, "REPLAN_REQUIRED", "RUNTIME_FIRST_EPISODE_INFEASIBLE"
        else:  # CONTINUE
            exit_eligible, status, code = False, "ACTIVE", "RUNTIME_FIRST_CONTINUE"

        return replace(
            plan,
            exit_eligible=exit_eligible,
            status=status,
            codes=tuple(dict.fromkeys((*plan.codes, code))),
        )

    @staticmethod
    def ensure_schedule_record(
        session: Session,
        episode: Episode,
        beat: Any,
        plan: BeatExecutionPlan,
        *,
        geometry_version: str | None = None,
        allocation_version: str | None = None,
    ) -> BeatExecutionScheduleRecord:
        """Materialize the first schedule version without rewriting history."""
        existing = session.scalar(
            select(BeatExecutionScheduleRecord).where(
                BeatExecutionScheduleRecord.beat_id == beat.id,
                BeatExecutionScheduleRecord.schedule_version == plan.schedule_version,
            )
        )
        if existing is not None:
            return existing
        row = BeatExecutionScheduleRecord(
            episode_id=episode.id,
            beat_id=beat.id,
            schedule_version=plan.schedule_version,
            geometry_version=geometry_version,
            allocation_version=allocation_version,
            schedule_json={
                "schema_version": plan.schema_version,
                "beat_id": plan.beat_id,
                "min_clip_budget": plan.min_clip_budget,
                "target_clip_budget": plan.target_clip_budget,
                "max_clip_budget": plan.max_clip_budget,
                "units": list(plan.scheduled_units),
            },
        )
        session.add(row)
        session.flush()
        return row
