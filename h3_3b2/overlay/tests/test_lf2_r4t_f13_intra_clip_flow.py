"""LF2-R4T-F13 section N: intra-Clip temporal QC attaches RAFT flow evidence
to the deterministic luminance-drift check for human review.

A real calibration pass over the preserved F12 live-run frame evidence
(docs/qc_calibration/f13_index.json) found raw mean flow magnitude does NOT
cleanly separate known-good from known-bad -- approved Clips legitimately
peaked higher than the one known-bad mid-Clip scene break. So this evidence
is attached for visibility only and must never change the temporal
component's status (the same "never force it" rule that applies to a false
PASS applies equally to a false WARNING/BLOCKING from an uncalibrated
signal).
"""

from __future__ import annotations

from h3_studio.production.post_render_quality import augment_temporal_with_flow_evidence


def test_transition_authorized_skips_flow_augmentation() -> None:
    temporal = {"status": "PASS", "code": None}
    result = augment_temporal_with_flow_evidence(
        temporal,
        pair_mean_flow={"0%->25%": 175.0},
        transition_authorized=True,
    )
    assert result == temporal


def test_no_flow_evidence_leaves_temporal_untouched() -> None:
    temporal = {"status": "PASS", "code": None}
    result = augment_temporal_with_flow_evidence(
        temporal, pair_mean_flow=None, transition_authorized=False
    )
    assert result == temporal


def test_flow_evidence_is_attached_without_changing_status() -> None:
    temporal = {"status": "PASS", "code": None}
    result = augment_temporal_with_flow_evidence(
        temporal,
        pair_mean_flow={"0%->25%": 8.0, "25%->50%": 175.0, "50%->75%": 10.0, "75%->100%": 6.0},
        transition_authorized=False,
    )
    assert result["status"] == "PASS"
    assert result["flow_pair_mean_flow"] == {
        "0%->25%": 8.0,
        "25%->50%": 175.0,
        "50%->75%": 10.0,
        "75%->100%": 6.0,
    }


def test_existing_blocking_temporal_status_is_preserved() -> None:
    temporal = {"status": "BLOCKING", "code": "TEMPORAL_VISUAL_DRIFT_SUSPECTED"}
    result = augment_temporal_with_flow_evidence(
        temporal,
        pair_mean_flow={"0%->25%": 175.0},
        transition_authorized=False,
    )
    assert result["status"] == "BLOCKING"
    assert result["code"] == "TEMPORAL_VISUAL_DRIFT_SUSPECTED"
