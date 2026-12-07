"""No-render episode runtime budgeting and pacing simulation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

# LF2-R4T-F14-Q3 sec.8: Act.target_runtime_sec / Scene.target_runtime_sec
# are real, authored, nullable seconds fields on the schema (db/models.py),
# but EpisodeRuntimeAllocator.allocate() below only ever reads
# episode.target_runtime_sec and each Beat's min/target/max_clip_budget --
# it never reads act.target_runtime_sec or scene.target_runtime_sec as an
# allocation input (confirmed by direct inspection of every `episode.acts`/
# `act.scenes` walk in this module). They are echoed into
# simulate_episode_pacing()'s diagnostic dict purely for display. Reported
# honestly rather than silently treated as live authority, and rather than
# building a new hierarchical allocator to consume them (out of this
# batch's narrow scope; no migration is needed either way since the fields
# already exist).
ACT_RUNTIME_TARGET_AUTHORITY = "AVAILABLE_BUT_NOT_LIVE"
SCENE_RUNTIME_TARGET_AUTHORITY = "AVAILABLE_BUT_NOT_LIVE"


@dataclass(frozen=True, slots=True)
class EpisodeRuntimeBudget:
    target_runtime_sec: float
    accepted_effective_runtime_sec: float
    remaining_runtime_sec: float
    start_effective_duration_sec: float
    continuation_effective_duration_sec: float
    authored_target_clip_count: int
    nearest_clip_count: int
    projected_final_runtime_sec: float
    projected_delta_sec: float
    tolerance_sec: float
    status: str
    allocation_version: str = ""
    geometry_version: str = ""
    estimated_total_clip_count: int = 0
    remaining_clip_count: int = 0
    predicted_final_runtime_sec: float = 0.0
    delta_from_target_sec: float = 0.0
    allocation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "r4t-f5-runtime-v1",
            "target_runtime_sec": self.target_runtime_sec,
            "accepted_effective_runtime_sec": self.accepted_effective_runtime_sec,
            "remaining_runtime_sec": self.remaining_runtime_sec,
            "start_effective_duration_sec": self.start_effective_duration_sec,
            "continuation_effective_duration_sec": self.continuation_effective_duration_sec,
            "authored_target_clip_count": self.authored_target_clip_count,
            "nearest_clip_count": self.nearest_clip_count,
            "projected_final_runtime_sec": self.projected_final_runtime_sec,
            "projected_delta_sec": self.projected_delta_sec,
            "tolerance_sec": self.tolerance_sec,
            "status": self.status,
            "allocation_version": self.allocation_version,
            "geometry_version": self.geometry_version,
            "estimated_total_clip_count": self.estimated_total_clip_count
            or self.nearest_clip_count,
            "remaining_clip_count": self.remaining_clip_count,
            "predicted_final_runtime_sec": self.predicted_final_runtime_sec
            or self.projected_final_runtime_sec,
            "delta_from_target_sec": self.delta_from_target_sec or self.projected_delta_sec,
            "runtime_tolerance_sec": self.tolerance_sec,
            "allocation": self.allocation or {},
        }


class EpisodeRuntimeAllocator:
    """Deterministic geometry-aware quota allocator for future story units."""

    schema_version = "r4t-f7-runtime-allocator-v1"

    def allocate(
        self,
        episode: Any,
        *,
        start_effective_duration_sec: float,
        continuation_effective_duration_sec: float,
        accepted_effective_runtime_sec: float = 0.0,
        tolerance_ratio: float = 0.02,
        planning_target_runtime_sec: float | None = None,
    ) -> dict[str, Any]:
        """LF2-R4T-F15-C: ``planning_target_runtime_sec``, when supplied, is
        the value ``_nearest_clip_count`` actually optimizes toward --
        allowing a caller to allocate toward a REDUCED planning target (e.g.
        ``episode.target_runtime_sec`` minus a production-expansion reserve)
        while ``episode.target_runtime_sec`` itself remains the real,
        unchanged hard cap, always echoed back verbatim as
        ``hard_runtime_cap_sec`` in the returned dict. Omitting this
        parameter (the default, ``None``) reproduces byte-identical legacy
        behavior -- every pre-existing caller (``dialogue_continuation.py``'s
        own baseline call, ``story/packet.py``, ``api/routes/review.py``)
        is completely unaffected unless it explicitly opts in.
        """
        if start_effective_duration_sec <= 0 or continuation_effective_duration_sec <= 0:
            raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
        hard_runtime_cap = float(episode.target_runtime_sec)
        target_runtime = (
            float(planning_target_runtime_sec)
            if planning_target_runtime_sec is not None
            else hard_runtime_cap
        )
        total_quota = _nearest_clip_count(
            target_runtime, start_effective_duration_sec, continuation_effective_duration_sec
        )
        beats = [
            beat
            for act in sorted(episode.acts, key=lambda item: item.sequence_number)
            for scene in sorted(act.scenes, key=lambda item: item.sequence_number)
            for beat in sorted(scene.beats, key=lambda item: item.sequence_number)
            if getattr(beat, "archived_at", None) is None
        ]
        accepted_by_beat = {
            str(beat.id): sum(
                1
                for clip in getattr(episode, "clips", ())
                if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
                and str(getattr(clip, "beat_id", "")) == str(beat.id)
            )
            for beat in beats
        }
        minimum = sum(
            max(int(beat.min_clip_budget), accepted_by_beat[str(beat.id)])
            for beat in beats
        )
        # A completed history can legitimately exceed the initial geometry
        # quota; preserve it and rebalance only future units.
        total_quota = max(total_quota, minimum)
        allocations = {
            str(beat.id): max(int(beat.min_clip_budget), accepted_by_beat[str(beat.id)])
            for beat in beats
        }
        capacity = {
            str(beat.id): int(beat.max_clip_budget) - allocations[str(beat.id)] for beat in beats
        }
        desired = {
            str(beat.id): max(int(beat.target_clip_budget) - allocations[str(beat.id)], 0)
            for beat in beats
        }
        remaining = total_quota - minimum
        while remaining > 0 and any(value > 0 for value in capacity.values()):
            weights = {
                key: desired[key] if desired[key] > 0 else capacity[key]
                for key in capacity
                if capacity[key] > 0
            }
            weight_total = sum(weights.values()) or 1
            shares = {
                key: min(capacity[key], max(1, (remaining * weight) // weight_total))
                for key, weight in weights.items()
            }
            added = 0
            for beat in beats:
                key = str(beat.id)
                if remaining <= 0:
                    break
                if capacity.get(key, 0) <= 0:
                    continue
                amount = min(capacity[key], max(1, shares.get(key, 0)))
                allocations[key] += amount
                capacity[key] -= amount
                remaining -= amount
                added += amount
            if added == 0:
                break
        total_allocated = sum(allocations.values())
        final_runtime = _runtime_for_count(
            total_allocated, start_effective_duration_sec, continuation_effective_duration_sec
        )
        geometry_version = hashlib.sha256(
            json.dumps(
                {
                    "start": start_effective_duration_sec,
                    "continue": continuation_effective_duration_sec,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:32]
        allocation_version = hashlib.sha256(
            json.dumps(
                {
                    "geometry": geometry_version,
                    "target": target_runtime,
                    "allocations": allocations,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:32]
        per_beats = {key: {"allocated_clip_count": value} for key, value in allocations.items()}
        per_scenes: dict[str, int] = {}
        per_acts: dict[str, int] = {}
        for act in episode.acts:
            act_total = 0
            for scene in act.scenes:
                scene_total = sum(allocations.get(str(beat.id), 0) for beat in scene.beats)
                per_scenes[str(scene.id)] = scene_total
                act_total += scene_total
            per_acts[str(act.id)] = act_total
        accepted_count = len(
            [
                clip
                for clip in getattr(episode, "clips", ())
                if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
            ]
        )
        return {
            "schema_version": self.schema_version,
            "target_runtime_sec": target_runtime,
            # LF2-R4T-F15-C: always the real, unmodified Episode field --
            # equal to target_runtime_sec above whenever no
            # planning_target_runtime_sec override was supplied (legacy
            # behavior), and the true hard cap a caller must validate actual
            # expansion against even when an override WAS supplied.
            "hard_runtime_cap_sec": hard_runtime_cap,
            "accepted_effective_runtime_sec": round(max(accepted_effective_runtime_sec, 0), 6),
            "remaining_runtime_sec": round(
                max(target_runtime - accepted_effective_runtime_sec, 0), 6
            ),
            "estimated_total_clip_count": total_allocated,
            "remaining_clip_count": max(total_allocated - accepted_count, 0),
            "predicted_final_runtime_sec": round(final_runtime, 6),
            "delta_from_target_sec": round(final_runtime - target_runtime, 6),
            "runtime_tolerance_sec": round(
                max(target_runtime * tolerance_ratio, continuation_effective_duration_sec), 6
            ),
            "allocation_version": allocation_version,
            "geometry_version": geometry_version,
            "geometry": {
                "start_effective_duration_sec": start_effective_duration_sec,
                "continuation_effective_duration_sec": continuation_effective_duration_sec,
            },
            "allocation": {"beats": per_beats, "scenes": per_scenes, "acts": per_acts},
            "authored_target_clip_count": sum(int(beat.target_clip_budget) for beat in beats),
            "beat_min_total": minimum,
            "beat_max_total": sum(int(beat.max_clip_budget) for beat in beats),
            "status": "ON_PACE"
            if abs(final_runtime - target_runtime)
            <= max(target_runtime * tolerance_ratio, continuation_effective_duration_sec)
            else "DISCRETE_GEOMETRY_DELTA",
        }


def build_episode_runtime_budget(
    *,
    target_runtime_sec: float,
    accepted_effective_runtime_sec: float,
    start_effective_duration_sec: float,
    continuation_effective_duration_sec: float,
    authored_target_clip_count: int = 0,
    tolerance_ratio: float = 0.02,
) -> EpisodeRuntimeBudget:
    if target_runtime_sec <= 0:
        raise ValueError("target runtime must be positive")
    if start_effective_duration_sec <= 0 or continuation_effective_duration_sec <= 0:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    candidates = range(1, max(2, int(target_runtime_sec / continuation_effective_duration_sec) + 4))
    projected = {
        count: start_effective_duration_sec
        + max(count - 1, 0) * continuation_effective_duration_sec
        for count in candidates
    }
    nearest = min(projected, key=lambda count: (abs(projected[count] - target_runtime_sec), count))
    final_runtime = projected[nearest]
    delta = final_runtime - target_runtime_sec
    tolerance = max(target_runtime_sec * tolerance_ratio, continuation_effective_duration_sec)
    status = "ON_PACE" if abs(delta) <= tolerance else "TOO_FAST" if delta < 0 else "TOO_SLOW"
    return EpisodeRuntimeBudget(
        target_runtime_sec=round(target_runtime_sec, 6),
        accepted_effective_runtime_sec=round(max(accepted_effective_runtime_sec, 0), 6),
        remaining_runtime_sec=round(max(target_runtime_sec - accepted_effective_runtime_sec, 0), 6),
        start_effective_duration_sec=round(start_effective_duration_sec, 6),
        continuation_effective_duration_sec=round(continuation_effective_duration_sec, 6),
        authored_target_clip_count=max(authored_target_clip_count, 0),
        nearest_clip_count=nearest,
        projected_final_runtime_sec=round(final_runtime, 6),
        projected_delta_sec=round(delta, 6),
        tolerance_sec=round(tolerance, 6),
        status=status,
        allocation_version="legacy-nearest-count",
        geometry_version=hashlib.sha256(
            f"{start_effective_duration_sec}:{continuation_effective_duration_sec}".encode()
        ).hexdigest()[:32],
        estimated_total_clip_count=nearest,
        remaining_clip_count=nearest,
        predicted_final_runtime_sec=round(final_runtime, 6),
        delta_from_target_sec=round(delta, 6),
    )


def resolve_candidate_runtime_source(candidate: Any) -> str:
    """LF2-R4T-F14-Q3 sec.6/10: classify where THIS approved Candidate's
    duration evidence actually came from -- ``ACTUAL_RENDER_METADATA`` when
    a real rendered-media duration is present in
    ``output_metadata_json`` (populated by the H3/ComfyUI render pipeline,
    never invented here), otherwise ``PROFILE_GEOMETRY_FALLBACK``.

    This is evidence/reporting only -- it does NOT change how
    ``EpisodeRuntimeAllocator``/``evaluate_shadow_runtime_authority`` sum
    Episode/Beat runtime (those remain the already-validated, geometry-based
    ``continuation_effective_duration_sec`` formula unchanged in this batch,
    per Q3's scope). This lets a caller report, per approved Clip, whether
    real render evidence existed for it without silently mixing that
    evidence into the aggregate calculation.
    """
    metadata = getattr(candidate, "output_metadata_json", None)
    if not isinstance(metadata, dict):
        return "PROFILE_GEOMETRY_FALLBACK"
    video_artifact = metadata.get("video_artifact")
    video_metadata = video_artifact.get("metadata") if isinstance(video_artifact, dict) else None
    actual = (
        metadata.get("media_duration_sec")
        or (video_metadata.get("duration_sec") if isinstance(video_metadata, dict) else None)
        or metadata.get("duration_sec")
    )
    return "ACTUAL_RENDER_METADATA" if isinstance(actual, (int, float)) and actual > 0 else "PROFILE_GEOMETRY_FALLBACK"


def _runtime_for_count(count: int, start: float, continuation: float) -> float:
    return 0.0 if count <= 0 else start + max(count - 1, 0) * continuation


def _nearest_clip_count(target: float, start: float, continuation: float) -> int:
    estimate = max(1, round((target - start) / continuation) + 1)
    candidates = range(max(1, estimate - 2), estimate + 3)
    return min(
        candidates,
        key=lambda count: (abs(_runtime_for_count(count, start, continuation) - target), count),
    )


def simulate_episode_pacing(
    episode: Any,
    *,
    start_effective_duration_sec: float,
    continuation_effective_duration_sec: float,
    tolerance_ratio: float = 0.02,
) -> dict[str, Any]:
    """Traverse the authored hierarchy without inventing future canon."""

    def runtime_for_clip_count(count: int) -> float:
        # F8 Section 20: ONLY global Clip #1 of the whole Episode uses START
        # duration. A Scene or Act does not have its own START Clip, so its
        # local pacing_range must never claim a START credit — every Scene
        # and Act tier uses continuation-only duration, matching the Beat
        # tier below. The single true START credit is applied exactly once,
        # at the episode level, by build_episode_runtime_budget /
        # EpisodeRuntimeAllocator (the ``runtime`` key below), which is the
        # authoritative projection.
        return max(count, 0) * continuation_effective_duration_sec

    acts: list[dict[str, Any]] = []
    beat_target_count = beat_min_count = beat_max_count = 0
    scene_target_count = 0
    for act in sorted(episode.acts, key=lambda item: item.sequence_number):
        scenes: list[dict[str, Any]] = []
        act_min = act_target = act_max = 0
        for scene in sorted(act.scenes, key=lambda item: item.sequence_number):
            beats: list[dict[str, Any]] = []
            scene_min = scene_target = scene_max = 0
            scene_target_count += int(scene.estimated_clip_budget or 0)
            for beat in sorted(scene.beats, key=lambda item: item.sequence_number):
                beat_min_count += beat.min_clip_budget
                beat_target_count += beat.target_clip_budget
                beat_max_count += beat.max_clip_budget
                scene_min += beat.min_clip_budget
                scene_target += beat.target_clip_budget
                scene_max += beat.max_clip_budget
                beat_accepted = sum(
                    1
                    for clip in getattr(episode, "clips", ())
                    if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
                    and str(getattr(clip, "beat_id", "")) == str(beat.id)
                )
                # F8 Section 20: Only global Clip #1 uses START duration.
                # Per-beat projection uses CONTINUE for all slots (the START credit
                # is applied at episode level by build_episode_runtime_budget /
                # EpisodeRuntimeAllocator which call _runtime_for_count correctly).
                beat_runtime = round(
                    beat.target_clip_budget * continuation_effective_duration_sec, 6
                )
                beats.append(
                    {
                        "beat_id": str(beat.id),
                        "title": beat.title,
                        "min_clips": beat.min_clip_budget,
                        "target_clips": beat.target_clip_budget,
                        "max_clips": beat.max_clip_budget,
                        "accepted_clips": beat_accepted,
                        "target_runtime_sec": beat_runtime,
                        "required_events": list(beat.required_events_json or []),
                        "note": (
                            "F8: per-beat uses CONTINUE duration; "
                            "START credit at episode level only."
                        ),
                    }
                )
            act_min += scene_min
            act_target += scene_target
            act_max += scene_max
            scenes.append(
                {
                    "scene_id": str(scene.id),
                    "title": scene.title,
                    "target_runtime_sec": scene.target_runtime_sec,
                    "estimated_clip_budget": scene.estimated_clip_budget,
                    "pacing_range": {
                        "min_clips": scene_min,
                        "target_clips": scene_target,
                        "max_clips": scene_max,
                        "min_runtime_sec": round(runtime_for_clip_count(scene_min), 6),
                        "target_runtime_sec_from_beats": round(
                            runtime_for_clip_count(scene_target), 6
                        ),
                        "max_runtime_sec": round(runtime_for_clip_count(scene_max), 6),
                    },
                    "beats": beats,
                }
            )
        acts.append(
            {
                "act_id": str(act.id),
                "title": act.title,
                "target_runtime_sec": act.target_runtime_sec,
                "pacing_range": {
                    "min_clips": act_min,
                    "target_clips": act_target,
                    "max_clips": act_max,
                    "min_runtime_sec": round(runtime_for_clip_count(act_min), 6),
                    "target_runtime_sec_from_beats": round(runtime_for_clip_count(act_target), 6),
                    "max_runtime_sec": round(runtime_for_clip_count(act_max), 6),
                },
                "scenes": scenes,
            }
        )
    runtime = build_episode_runtime_budget(
        target_runtime_sec=float(episode.target_runtime_sec),
        accepted_effective_runtime_sec=0,
        start_effective_duration_sec=start_effective_duration_sec,
        continuation_effective_duration_sec=continuation_effective_duration_sec,
        authored_target_clip_count=scene_target_count,
        tolerance_ratio=tolerance_ratio,
    )
    try:
        allocation = EpisodeRuntimeAllocator().allocate(
            episode,
            start_effective_duration_sec=start_effective_duration_sec,
            continuation_effective_duration_sec=continuation_effective_duration_sec,
            tolerance_ratio=tolerance_ratio,
        )
    except ValueError:
        allocation = {}
    return {
        "schema_version": "r4t-f5-simulator-v1",
        "episode_id": str(episode.id),
        "target_runtime_sec": episode.target_runtime_sec,
        "budget_counts": {
            "scene_estimated_clip_total": scene_target_count,
            "beat_min_total": beat_min_count,
            "beat_target_total": beat_target_count,
            "beat_max_total": beat_max_count,
        },
        # This block, unlike the per-Beat/Scene/Act pacing_range entries
        # above, aggregates the WHOLE episode's global ordered Clip sequence,
        # so it is the one place the single true START credit for global
        # Clip #1 belongs (episode.target_runtime_sec is compared against
        # this, not against a sum of the local tiers).
        "projected_runtime_range_sec": {
            "min": round(_runtime_for_count(beat_min_count, start_effective_duration_sec, continuation_effective_duration_sec), 6),
            "target_from_beats": round(_runtime_for_count(beat_target_count, start_effective_duration_sec, continuation_effective_duration_sec), 6),
            "target_from_authored_scenes": round(_runtime_for_count(scene_target_count, start_effective_duration_sec, continuation_effective_duration_sec), 6),
            "max": round(_runtime_for_count(beat_max_count, start_effective_duration_sec, continuation_effective_duration_sec), 6),
        },
        "runtime": {**runtime.to_dict(), **allocation},
        "acts": acts,
    }
