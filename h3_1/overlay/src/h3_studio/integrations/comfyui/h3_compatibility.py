"""PR-5A: read-only MiniMax H3 ComfyUI compatibility readiness contract.

Production H3 rendering depends on a local ComfyUI patch file
(``comfy_extras/nodes_minimax_h3.py``) whose exact revision was qualified
during Tier-2. This module never patches, repairs, downloads, or modifies
ComfyUI in any way -- it only answers "does the currently installed file
match the qualified compatibility contract?" so a production submission can
fail closed with an actionable reason instead of a downstream ComfyUI/H3
render failure.

The expected hash is an app-owned compatibility contract, centrally defined
here (not scattered as an inline literal inside runtime/submission code).
Update ``H3_COMPATIBILITY_EXPECTED_SHA256`` when a newly qualified
ComfyUI/H3 patch revision is adopted, alongside a provenance note pointing
at the qualification evidence that justified the change.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

# Qualified during Tier-2 H3 production readiness (P1-P11); see
# docs/19_CURRENT_MACHINE_AND_PROJECT_HANDOFF_2026-09-14_TIER2_COMPLETE.md.
H3_COMPATIBILITY_RELATIVE_PATH = "comfy_extras/nodes_minimax_h3.py"
# H3-1 (h3_1_compat): the check now follows the ComfyUI that is actually running (/mnt/c/ai_tools/comfyui-next,
# see core/config.py comfyui_installation_root). Expected hash = the real SHA256 of its
# comfy_extras/nodes_minimax_h3.py, which is the OFFICIAL ComfyUI v0.47.1 file (byte-identical to the blob of
# git tag v0.47.1; no local overlay any more). The old qualified overlay hash was
# 6c38809a29e0f604cbd2dd8dc3612949670bcea67c25a08bd3183c3b5c05e2b7 (legacy 0.33 tree, kept on disk, no longer checked).
H3_COMPATIBILITY_EXPECTED_SHA256 = (
    "32da0ea654f884b6c9dac74caaf81f1354dfd27686109b1b81952a24689f6492"
)

H3CompatibilityStatus = Literal[
    "READY",
    "MISSING_ROOT",
    "MISSING_FILE",
    "UNREADABLE",
    "INCOMPATIBLE",
    "UNKNOWN_COMPATIBILITY",
]

# PR-5A.1: every non-READY status fails a REAL H3 production submission
# closed -- a required compatibility dependency being absent (MISSING_ROOT/
# MISSING_FILE), unreadable, incompatible, or unverifiable
# (UNKNOWN_COMPATIBILITY, currently reachable only when no expected hash is
# configured to compare against -- "cannot compute required compatibility
# evidence" must block, not pass by default) are all equally disqualifying
# for a real submission. There is no "probably fine" non-READY state.
#
# The correct way to keep this from over-gating code/test/dev paths that
# never assemble a real ComfyUI tree is NOT to weaken this set -- it is to
# never pass a real comfyui_root into the check for those paths at all
# (see AppSettings.resolved_h3_compatibility_root, gated on
# environment == "test", the same established convention already used by
# integrations/runtime/service.py for the LLM startup path). Submission
# callers that legitimately need to test against a specific fixture root
# still can, explicitly, via submit_prepared_candidate_generation's
# comfyui_root parameter -- this frozenset only decides what a REAL check
# result means, once one has actually been requested.
H3_COMPATIBILITY_BLOCKS_SUBMISSION: frozenset[H3CompatibilityStatus] = frozenset(
    {"MISSING_ROOT", "MISSING_FILE", "UNREADABLE", "INCOMPATIBLE", "UNKNOWN_COMPATIBILITY"}
)


@dataclass(frozen=True, slots=True)
class H3CompatibilityReport:
    status: H3CompatibilityStatus
    reason: str
    checked_relative_path: str
    expected_sha256: str
    observed_sha256: str | None
    checked_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "checked_relative_path": self.checked_relative_path,
            "expected_sha256": self.expected_sha256,
            "observed_sha256": self.observed_sha256,
            "checked_at": self.checked_at,
        }


def check_h3_comfyui_compatibility(
    comfyui_root: Path | None,
    *,
    expected_sha256: str = H3_COMPATIBILITY_EXPECTED_SHA256,
    relative_path: str = H3_COMPATIBILITY_RELATIVE_PATH,
) -> H3CompatibilityReport:
    """Read-only compatibility probe. Never writes/patches/downloads.

    ``comfyui_root`` should be the resolved ComfyUI installation root (the
    directory containing ``comfy_extras/``), not a hardcoded absolute path
    -- callers resolve it from configuration
    (``AppSettings.resolved_comfyui_installation_root``).
    """
    checked_at = datetime.now(UTC).isoformat()

    def _report(
        status: H3CompatibilityStatus, reason: str, observed: str | None
    ) -> H3CompatibilityReport:
        return H3CompatibilityReport(
            status=status,
            reason=reason,
            checked_relative_path=relative_path,
            expected_sha256=expected_sha256,
            observed_sha256=observed,
            checked_at=checked_at,
        )

    if comfyui_root is None:
        return _report(
            "MISSING_ROOT", "no ComfyUI installation root is configured", None
        )

    target = comfyui_root / relative_path
    if not target.exists():
        return _report(
            "MISSING_FILE",
            "expected H3 compatibility file was not found at the configured ComfyUI root",
            None,
        )

    try:
        observed = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError as exc:
        return _report(
            "UNREADABLE",
            f"H3 compatibility file could not be read ({exc.__class__.__name__})",
            None,
        )

    if not expected_sha256:
        return _report(
            "UNKNOWN_COMPATIBILITY",
            "no expected compatibility hash is configured to compare against",
            observed,
        )

    if observed != expected_sha256:
        return _report(
            "INCOMPATIBLE",
            "observed file hash does not match the qualified compatibility contract",
            observed,
        )

    return _report(
        "READY", "observed file hash matches the qualified compatibility contract", observed
    )
