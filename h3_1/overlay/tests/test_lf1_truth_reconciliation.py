from __future__ import annotations

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.episode_resume import actual_ending_state_needs_audit
from h3_studio.production.next_target import resolve_next_production_target


def test_structured_approval_without_observations_requires_audit() -> None:
    assert actual_ending_state_needs_audit(
        {
            "location": "harbor",
            "character_states": {"S1": {"position": "", "mouth_state": ""}},
            "camera": {"shot": "", "movement": ""},
            "continuity_notes": "",
            "story_state": "",
        }
    )
    assert not actual_ending_state_needs_audit({"story_state": {"goal": "continue"}})


def test_next_target_uses_approved_canonical_latent_and_continue_role(session) -> None:
    project = Project(
        name="LF1",
        slug="lf1",
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"story_state": {"goal": "continue"}},
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="mutable/clip1.safetensors",
        canonical_latent_path="/canonical/clip_000001.safetensors",
    )
    clip.canonical_candidate = candidate
    session.add(project)
    session.flush()
    episode.last_canonical_clip_id = clip.id
    session.commit()

    target = resolve_next_production_target(session, episode.id, runtime_first_enabled=True)

    assert target.clip_index == 2
    assert target.last_canonical_candidate_id == candidate.id
    assert target.load_latent_path == "/canonical/clip_000001.safetensors"
    assert target.selection.role.value == "CONTINUE"
    assert target.selection.profile.key == "h3_continue_voicelock_22_22"
