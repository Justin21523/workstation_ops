"""LF2-R4T-F15-A: minimal, additive ProductionCommand checkpoint compatibility.

No new database column. The stamp lives inside the existing
``ProductionCommand.checkpoint_json`` JSON column (already ``default=dict,
nullable=False`` -- db/models.py) under a dedicated ``"compatibility"``
namespace, written once at TARGET_RESOLVED time and never mutated afterward.

Every BLOCKING field here answers a real, specific question: "if this value
changed, why can't we safely replay this checkpoint?" --

* ``expected_last_canonical_clip_id`` -- ``resume_production_command`` does
  NOT replay stored plan content; it re-derives everything fresh via
  ``auto_produce_next``. But for the ``REGENERATE_AFTER_REJECTION`` resume
  path specifically, the persisted ``source_candidate_id`` /
  ``parent_candidate_id`` is reused as-is (continuous_production.py:244-271).
  If the Episode's actual canonical predecessor
  (``Episode.last_canonical_clip_id`` -- the same field
  ``production/candidate_approval.py:216`` already treats as sole authority)
  has moved on since the command was created, blindly reusing the stale
  parent pointer would silently continue from a Clip that is no longer
  canonical. This is the one real replay-safety risk identified by the
  grounding research for this milestone.

Fields that do NOT answer a real replay-safety question for this specific
resume mechanism (planner/production contract "version", story-packet
content hash, workflow_profile_key) are recorded as *informational* evidence
only (``informational_fingerprint``), never as a blocking gate -- per
explicit instruction: a field earns a hard gate only when a real drift
scenario can be named for it. ``auto_produce_next`` re-runs the full current
pipeline (current quality gates, current contract, current prompt compiler)
on every resume regardless of what a stale command's snapshot says, so a
"planner contract changed" fact does not, by itself, make a resume unsafe.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from h3_studio.production.semantic_hash import canonical_fingerprint
from h3_studio.versioning import git_revision

CHECKPOINT_SCHEMA_VERSION = 1
FINGERPRINT_SPEC_VERSION = 1

COMPATIBLE = "COMPATIBLE"
LEGACY_UNVERIFIABLE = "LEGACY_UNVERIFIABLE"
STALE_CANONICAL_AUTHORITY = "STALE_CANONICAL_AUTHORITY"
INCOMPATIBLE_SCHEMA_OR_CONTRACT = "INCOMPATIBLE_SCHEMA_OR_CONTRACT"

# LF2-R4T-F15-B: promoted to production/semantic_hash.py so every module
# needing this convention shares exactly one algorithm. Kept as a
# module-local alias so existing call sites below need no further change.
_canonical_fingerprint = canonical_fingerprint


def build_checkpoint_compatibility_stamp(
    *,
    last_canonical_clip_id: str | None,
    target_clip_id: str | None,
    target_beat_id: str | None,
    workflow_profile_key: str | None,
) -> dict[str, Any]:
    """Called once, at TARGET_RESOLVED time, to populate
    ``command.checkpoint_json["compatibility"]``. Immutable for that
    checkpoint afterward -- callers must never overwrite an existing stamp on
    the same command."""

    informational_inputs = {
        "workflow_profile_key": workflow_profile_key,
        "target_beat_id": target_beat_id,
    }
    return {
        "checkpoint_schema_version": CHECKPOINT_SCHEMA_VERSION,
        "written_at_git_revision": git_revision(),
        "expected_last_canonical_clip_id": last_canonical_clip_id,
        "target_clip_id": target_clip_id,
        "informational_fingerprint": {
            "fingerprint_spec_version": FINGERPRINT_SPEC_VERSION,
            "value": _canonical_fingerprint(informational_inputs),
            "inputs": sorted(informational_inputs.keys()),
            "note": (
                "Recorded for forensic/debugging visibility only -- NOT a "
                "blocking compatibility gate. auto_produce_next re-resolves "
                "workflow/target authority fresh on every resume, so a "
                "changed workflow_profile_key alone does not make a stale "
                "checkpoint unsafe to resume."
            ),
        },
    }


@dataclass(frozen=True, slots=True)
class ResumeCompatibilityResult:
    status: str
    reasons: tuple[str, ...]

    @property
    def may_resume(self) -> bool:
        return self.status == COMPATIBLE

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "reasons": list(self.reasons), "may_resume": self.may_resume}


def evaluate_resume_compatibility(
    *,
    checkpoint_json: dict[str, Any] | None,
    current_last_canonical_clip_id: str | None,
) -> ResumeCompatibilityResult:
    """Fail-closed by construction: any branch this function cannot
    positively confirm COMPATIBLE returns a blocking status. Never mutates
    anything; never fabricates a stamp for a command that does not have one."""

    checkpoint = checkpoint_json or {}
    if not checkpoint.get("target"):
        # No production target was ever resolved/snapshotted for this
        # command (e.g. it failed during target resolution itself). There is
        # no canonical-predecessor claim to go stale, so there is nothing
        # for this gate to protect against -- resuming just re-runs target
        # resolution fresh, exactly as it always has.
        return ResumeCompatibilityResult(status=COMPATIBLE, reasons=())

    compat = checkpoint.get("compatibility")
    if not isinstance(compat, dict) or "checkpoint_schema_version" not in compat:
        return ResumeCompatibilityResult(
            status=LEGACY_UNVERIFIABLE,
            reasons=(
                "This command's checkpoint_json carries no F15-A compatibility "
                "stamp (predates this milestone or was never stamped). The "
                "checkpoint could carry creative/canonical authority that is "
                "no longer current -- resuming it without verification is "
                "refused. An operator must start a fresh production attempt, "
                "or explicitly confirm this specific legacy command through "
                "whatever recovery path is available (see remaining backlog: "
                "no dedicated legacy-confirmation endpoint exists today).",
            ),
        )

    stamp_version = compat.get("checkpoint_schema_version")
    if not isinstance(stamp_version, int) or stamp_version > CHECKPOINT_SCHEMA_VERSION:
        return ResumeCompatibilityResult(
            status=INCOMPATIBLE_SCHEMA_OR_CONTRACT,
            reasons=(
                f"Checkpoint stamp schema_version={stamp_version!r} is not "
                f"understood by this code (knows up to "
                f"{CHECKPOINT_SCHEMA_VERSION}). Refusing to resume rather than "
                "guessing at an unknown checkpoint shape.",
            ),
        )

    expected = compat.get("expected_last_canonical_clip_id")
    if expected != current_last_canonical_clip_id:
        return ResumeCompatibilityResult(
            status=STALE_CANONICAL_AUTHORITY,
            reasons=(
                "The Episode's canonical predecessor has changed since this "
                f"command's checkpoint was written (expected={expected!r}, "
                f"current={current_last_canonical_clip_id!r}). Resuming would "
                "risk continuing from a Clip that is no longer the "
                "authoritative canonical previous Candidate.",
            ),
        )

    return ResumeCompatibilityResult(status=COMPATIBLE, reasons=())


__all__ = [
    "CHECKPOINT_SCHEMA_VERSION",
    "COMPATIBLE",
    "FINGERPRINT_SPEC_VERSION",
    "INCOMPATIBLE_SCHEMA_OR_CONTRACT",
    "LEGACY_UNVERIFIABLE",
    "STALE_CANONICAL_AUTHORITY",
    "ResumeCompatibilityResult",
    "build_checkpoint_compatibility_stamp",
    "evaluate_resume_compatibility",
]
