"""Batch L2.6B-R1 -- face-attribution root-cause fix regression suite.

Covers the parts testable without the ML conda env (torch/insightface are
not installed in the backend .venv): the pure greedy-bipartite competitive
assignment algorithm (the actual fix for the real wrong-reference
inversion), and the median-based (not max-based) face-track aggregation
fix. The qualification report holds the real, live-model evidence
(frame-by-frame reproduction on the exact real fixture, real multi-speaker
qualification) this repo's backend .venv cannot execute directly.
"""

from __future__ import annotations

from h3_studio.production.qc_speaker_mouth_fusion import build_face_track_observation
from h3_studio.qc.inference_runner import greedy_bipartite_face_assignment

# ---------------------------------------------------------------------------
# Section 3-4: the actual competitive-assignment fix
# ---------------------------------------------------------------------------


def test_competitive_assignment_resolves_the_real_inversion_shape() -> None:
    """Reproduces (with the real observed numbers from the qualification
    report) the exact scenario that exposed the bug: two faces, two
    characters, where a strong 'distractor' face scores moderately
    against BOTH references while the weaker, correctly-posed face for
    each character still legitimately wins its own reference query once
    faces cannot be double-claimed."""
    # face 0 = Luca (weaker pose, det_score lower); face 1 = Alberto (frontal, strong)
    candidates = [
        (0, "luca", 0.427, {"det_score": 0.62}),
        (0, "alberto", 0.319, {"det_score": 0.62}),
        (1, "luca", 0.495, {"det_score": 0.86}),  # the real distractor case
        (1, "alberto", 0.677, {"det_score": 0.86}),
    ]
    result = greedy_bipartite_face_assignment(candidates, character_keys=["luca", "alberto"])
    # Alberto's face (1) legitimately wins alberto's query (0.677, the
    # highest score overall) -- luca's query must then resolve to the
    # ONLY remaining face (0), never re-claim face 1.
    assert result["alberto"][0] == 0.677
    assert result["luca"][0] == 0.427


def test_competitive_assignment_never_double_claims_a_face() -> None:
    candidates = [
        (0, "a", 0.9, {}),
        (0, "b", 0.8, {}),
        (1, "a", 0.5, {}),
        (1, "b", 0.95, {}),
    ]
    result = greedy_bipartite_face_assignment(candidates, character_keys=["a", "b"])
    # Highest overall score is (1, "b", 0.95) -- assigned first, claiming
    # face 1 and character b. Next highest unclaimed-face/character pair
    # is (0, "a", 0.9).
    assert result["b"][0] == 0.95
    assert result["a"][0] == 0.9


def test_competitive_assignment_handles_more_characters_than_faces() -> None:
    candidates = [
        (0, "a", 0.7, {}),
        (0, "b", 0.6, {}),
        (0, "c", 0.5, {}),
    ]
    result = greedy_bipartite_face_assignment(candidates, character_keys=["a", "b", "c"])
    assert result["a"][0] == 0.7
    assert result["b"] == (None, None)
    assert result["c"] == (None, None)


def test_competitive_assignment_no_candidates_returns_none_for_all() -> None:
    result = greedy_bipartite_face_assignment([], character_keys=["luca", "alberto"])
    assert result == {"luca": (None, None), "alberto": (None, None)}


def test_competitive_assignment_never_hardcodes_character_names() -> None:
    candidates = [(0, "zephyr", 0.8, {}), (1, "orion", 0.7, {})]
    result = greedy_bipartite_face_assignment(candidates, character_keys=["zephyr", "orion"])
    assert result["zephyr"][0] == 0.8
    assert result["orion"][0] == 0.7


# ---------------------------------------------------------------------------
# Section 5: single noisy frame cannot override stable track identity
# ---------------------------------------------------------------------------


def test_single_lucky_frame_cannot_override_weak_track() -> None:
    """A single high-similarity frame among otherwise weak/borderline
    frames must NOT be enough to classify the whole track IDENTIFIED --
    the median (a stable statistic), not the max, drives the decision."""
    track = build_face_track_observation(
        character_subject_key="luca", sampled_frames=8,
        frame_similarities=[0.30, 0.32, 0.28, 0.31, 0.29, 0.33, 0.30, 0.95],  # one lucky outlier
    )
    assert track.identity_state != "IDENTIFIED"
    assert track.best_similarity == 0.95
    assert track.median_similarity is not None and track.median_similarity < 0.55


def test_stable_majority_matched_track_is_identified() -> None:
    track = build_face_track_observation(
        character_subject_key="luca", sampled_frames=8,
        frame_similarities=[0.60, 0.62, 0.58, 0.61, 0.59, 0.63, 0.60, 0.20],  # one weak outlier
    )
    assert track.identity_state == "IDENTIFIED"
    assert track.median_similarity is not None and track.median_similarity >= 0.55


def test_median_similarity_field_always_present_when_detected() -> None:
    track = build_face_track_observation(
        character_subject_key="luca", sampled_frames=4, frame_similarities=[0.5, 0.6, 0.7, None]
    )
    assert track.median_similarity is not None


# ---------------------------------------------------------------------------
# Section 9: position independence re-verified after the fix
# ---------------------------------------------------------------------------


def test_competitive_assignment_output_has_no_position_fields() -> None:
    candidates = [(0, "luca", 0.7, {"det_score": 0.8, "bbox": [10, 10, 50, 50]}), (1, "alberto", 0.6, {"det_score": 0.7, "bbox": [200, 10, 250, 50]})]
    result = greedy_bipartite_face_assignment(candidates, character_keys=["luca", "alberto"])
    # The result keys are character identities; no "left"/"right"/side
    # concept appears anywhere in the assignment's own vocabulary.
    assert set(result.keys()) == {"luca", "alberto"}
