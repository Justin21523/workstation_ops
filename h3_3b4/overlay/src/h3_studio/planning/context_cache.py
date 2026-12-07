"""Bounded planner context cache and stable-prefix projection."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


def _json(value: object) -> str:
    # Keep the same human-readable encoding as ``stable_planner_json`` so
    # existing evidence viewers and prompt-token benchmarks remain comparable.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _hash(value: object) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PlannerCacheKey:
    authority_hash: str
    schema_version: str
    profile_key: str


@dataclass(frozen=True, slots=True)
class PlannerPayloadParts:
    stable_prefix: str
    dynamic_suffix: str
    key: PlannerCacheKey
    stable_tokens_estimate: int
    dynamic_tokens_estimate: int


class PlannerContextCache:
    """Small process-local LRU cache for immutable authority prefixes.

    This cache stores serialized data only. It never stores a mutable ORM
    object or a generated ClipSpec, and every revision-bearing authority value
    participates in the key, so story edits and canonical approvals naturally
    invalidate the entry.
    """

    def __init__(self, *, max_entries: int = 8) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self.max_entries = max_entries
        self._entries: OrderedDict[PlannerCacheKey, str] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get_or_set(self, key: PlannerCacheKey, prefix: str) -> tuple[str, bool]:
        cached = self._entries.get(key)
        if cached is not None:
            self._entries.move_to_end(key)
            self.hits += 1
            return cached, True
        self._entries[key] = prefix
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
        self.misses += 1
        return prefix, False

    def clear(self) -> None:
        self._entries.clear()

    def stats(self) -> dict[str, int]:
        return {"hits": self.hits, "misses": self.misses, "entries": len(self._entries)}


# A bounded process-local cache is shared by the short-lived API service
# instances used by production routes.  It contains only serialized prefixes;
# it is safe to discard on restart and never carries a ClipSpec or ORM object.
DEFAULT_PLANNER_CONTEXT_CACHE = PlannerContextCache(max_entries=16)


def split_planner_payload(
    payload: dict[str, Any],
    *,
    schema_version: str = "r4t-f7-v1",
    profile_key: str = "qwen3.6-35b-a3b",
    cache: PlannerContextCache | None = None,
) -> PlannerPayloadParts:
    """Return a stable authority prefix followed by current clip context."""
    stable_keys = (
        "contract",
        "episode_authority",
        # Keep compatibility with external planner payloads that use the
        # shorter alias, while the application-native packet uses the
        # explicit name above.
        "creative_authority",
        "output_rules",
        "reference_authority",
    )
    stable_payload = {key: payload.get(key) for key in stable_keys}
    # Reference and speaker authority are stable for a planning revision but
    # are nested in production authority alongside dynamic pacing. Keep the
    # complete section in the suffix to avoid accidentally caching progress.
    dynamic_payload = {key: value for key, value in payload.items() if key not in stable_keys}
    # Authority revisions participate in invalidation, while per-request
    # counters and transient pacing fields do not.  This gives repeated
    # planning calls a real stable-prefix hit without allowing an approval,
    # story-memory edit, current Beat edit, or canonical ending change to reuse
    # stale authority.
    revision_fields = {
        key: payload.get(key)
        for key in (
            "contract",
            "episode_authority",
            "creative_authority",
            "reference_authority",
            "output_rules",
            "canonical_reality",
        )
        if key in payload
    }
    key = PlannerCacheKey(
        authority_hash=_hash(revision_fields),
        schema_version=schema_version,
        profile_key=profile_key,
    )
    raw_prefix = _json({"stable_authority": stable_payload})
    if cache is not None:
        stable_prefix, _hit = cache.get_or_set(key, raw_prefix)
    else:
        stable_prefix = raw_prefix
    dynamic_suffix = _json(dynamic_payload)
    return PlannerPayloadParts(
        stable_prefix=stable_prefix,
        dynamic_suffix=dynamic_suffix,
        key=key,
        stable_tokens_estimate=max(1, len(stable_prefix.encode("utf-8")) // 4),
        dynamic_tokens_estimate=max(1, len(dynamic_suffix.encode("utf-8")) // 4),
    )
