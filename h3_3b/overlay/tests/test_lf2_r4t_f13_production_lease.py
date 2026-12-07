"""LF2-R4T-F13: single-flight production-work ownership per Episode.

Live-run finding: a manual retry and an automatic Phase B regeneration
could both reach the LLM/render runtime for the same Episode concurrently.
This backend tracks in-flight work via two separate tables
(ProductionCommand for review-triggered Phase B, PipelineRun for
auto-prepare-next) -- the lease must correctly serialize across both.
"""

from __future__ import annotations

import uuid

from h3_studio.db.base import Base
from h3_studio.db.models import Episode, PipelineRun, ProductionCommand, Project
from h3_studio.production.production_lease import (
    already_in_progress_response,
    get_active_lease,
    release_episode_production_lease,
    try_claim_episode_production_lease,
)


def _episode(session) -> Episode:
    project = Project(name="Lease", slug="lease")
    episode = Episode(project=project, episode_number=1, title="Episode")
    session.add(project)
    session.add(episode)
    session.commit()
    return episode


def test_claim_succeeds_when_no_lease_held(session) -> None:
    episode = _episode(session)
    command_id = uuid.uuid4()
    assert try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=command_id, kind="COMMAND"
    )
    session.commit()
    session.refresh(episode)
    assert episode.active_production_command_id == command_id
    assert episode.active_production_command_kind == "COMMAND"


def test_claim_fails_when_another_command_already_holds_it(session) -> None:
    episode = _episode(session)
    first = uuid.uuid4()
    second = uuid.uuid4()
    assert try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=first, kind="COMMAND"
    )
    session.commit()
    assert not try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=second, kind="PIPELINE_RUN"
    )


def test_release_only_clears_the_matching_command(session) -> None:
    episode = _episode(session)
    holder = uuid.uuid4()
    stranger = uuid.uuid4()
    try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=holder, kind="COMMAND"
    )
    session.commit()

    release_episode_production_lease(session, episode_id=episode.id, command_id=stranger)
    session.commit()
    session.refresh(episode)
    assert episode.active_production_command_id == holder, "a stranger must never release someone else's lease"

    release_episode_production_lease(session, episode_id=episode.id, command_id=holder)
    session.commit()
    session.refresh(episode)
    assert episode.active_production_command_id is None


def test_get_active_lease_resolves_a_production_command(session) -> None:
    episode = _episode(session)
    command = ProductionCommand(
        episode_id=episode.id,
        candidate_id=None,
        command_type="ADVANCE_AFTER_APPROVAL",
        idempotency_key="test-key-1",
        source="TEST",
        payload_hash="x",
        status="RUNNING",
        current_stage="RENDERING",
    )
    session.add(command)
    session.flush()
    try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=command.id, kind="COMMAND"
    )
    session.commit()

    lease = get_active_lease(session, episode_id=episode.id)
    assert lease is not None
    assert lease.command_id == command.id
    assert lease.kind == "COMMAND"
    assert lease.current_stage == "RENDERING"
    body = already_in_progress_response(lease)
    assert body["status"] == "ALREADY_IN_PROGRESS"
    assert body["command_id"] == str(command.id)


def test_get_active_lease_resolves_a_pipeline_run(session) -> None:
    from datetime import datetime

    episode = _episode(session)
    run = PipelineRun(
        episode_id=episode.id,
        stage="RESOURCE_ACQUIRE",
        status="RUNNING",
        automation_mode="ASSISTED",
        idempotency_key="test-key-2",
        started_at=datetime.now(),
    )
    session.add(run)
    session.flush()
    try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=run.id, kind="PIPELINE_RUN"
    )
    session.commit()

    lease = get_active_lease(session, episode_id=episode.id)
    assert lease is not None
    assert lease.command_id == run.id
    assert lease.kind == "PIPELINE_RUN"
    assert lease.current_stage == "RESOURCE_ACQUIRE"


def test_a_completed_commands_lease_is_not_reported_active(session) -> None:
    episode = _episode(session)
    command = ProductionCommand(
        episode_id=episode.id,
        candidate_id=None,
        command_type="ADVANCE_AFTER_APPROVAL",
        idempotency_key="test-key-3",
        source="TEST",
        payload_hash="x",
        status="RUNNING",
    )
    session.add(command)
    session.flush()
    try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=command.id, kind="COMMAND"
    )
    session.commit()

    command.status = "COMPLETE"
    session.commit()

    assert get_active_lease(session, episode_id=episode.id) is None
    # The lease must also have been released, freeing a fresh claim.
    session.refresh(episode)
    assert episode.active_production_command_id is None


def test_stale_lease_is_auto_recovered(session) -> None:
    from datetime import datetime, timedelta

    episode = _episode(session)
    command = ProductionCommand(
        episode_id=episode.id,
        candidate_id=None,
        command_type="ADVANCE_AFTER_APPROVAL",
        idempotency_key="test-key-4",
        source="TEST",
        payload_hash="x",
        status="RUNNING",
        heartbeat_at=datetime.now() - timedelta(seconds=999),
    )
    session.add(command)
    session.flush()
    try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=command.id, kind="COMMAND"
    )
    session.commit()

    assert get_active_lease(session, episode_id=episode.id, stale_after_sec=180) is None
    new_holder = uuid.uuid4()
    assert try_claim_episode_production_lease(
        session, episode_id=episode.id, command_id=new_holder, kind="COMMAND"
    )


def test_concurrent_claims_only_one_winner(settings) -> None:
    """Real multi-threaded concurrency proof (not just sequential calls):
    simulate a manual Desktop retry, an automatic Phase B regeneration, and
    a Discord retry all racing to claim the same Episode's lease at once.
    Exactly one must win -- this is the actual invariant the live-run race
    (RESOURCE_TRANSITION_IN_PROGRESS) needed upstream of the runtime lock."""
    import threading

    from h3_studio.db.session import create_database_engine, create_session_factory

    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as setup_session:
        episode = _episode(setup_session)
        episode_id = episode.id

    results: list[bool] = []
    lock = threading.Lock()
    barrier = threading.Barrier(3)

    def attempt(kind: str) -> None:
        barrier.wait()
        with factory() as thread_session:
            claimed = try_claim_episode_production_lease(
                thread_session,
                episode_id=episode_id,
                command_id=uuid.uuid4(),
                kind=kind,  # type: ignore[arg-type]
            )
            thread_session.commit()
        with lock:
            results.append(claimed)

    threads = [
        threading.Thread(target=attempt, args=("COMMAND",)),
        threading.Thread(target=attempt, args=("COMMAND",)),
        threading.Thread(target=attempt, args=("PIPELINE_RUN",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(results) == 1, f"exactly one caller must win the race, got {results}"
