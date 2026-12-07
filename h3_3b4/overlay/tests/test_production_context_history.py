from datetime import UTC, datetime

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.production_context import build_production_context


def test_failed_and_superseded_candidates_are_not_active(session) -> None:
    project = Project(name="History", slug="history", settings_json={})
    episode = Episode(
        project=project, episode_number=1, title="Episode", bible_json={"premise": "x"}
    )
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    session.add_all(
        [
            Candidate(clip=clip, candidate_number=1, status=CandidateStatus.FAILED),
            Candidate(
                clip=clip,
                candidate_number=2,
                status=CandidateStatus.PREPARED,
                superseded_at=datetime.now(UTC),
                superseded_reason="old attempt",
            ),
        ]
    )
    session.commit()
    context = build_production_context(
        session,
        episode.id,
        runtime={"llm_available": True, "comfyui_available": True},
    )
    assert context["active_candidate"]["id"] is None
    assert context["phase"] == "PRE_PLANNING"
    assert not any(
        item["code"] == "REFERENCE_STAGING_REQUIRED" for item in context["preflight"]["checks"]
    )
