"""The Postgres-backed job queue, its runner and worker, and analysis runs on top of it.

SQLite ignores ``FOR UPDATE SKIP LOCKED``, so concurrency between workers is not exercised
here; everything else in the state machine is.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update
from sqlalchemy.orm import Session
from tests.unit.test_saved_analyses_and_ownership import ALICE, ORG, _request_body

from pe_analyst.auth.dependencies import get_current_user
from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.models import (
    DealAnalysisModel,
    JobModel,
    OrganizationMemberModel,
    OrganizationModel,
    UserModel,
)
from pe_analyst.deals.api import get_narrator
from pe_analyst.jobs.queue import JobQueue
from pe_analyst.jobs.runner import (
    JobKind,
    abandon_unfinished,
    recover_expired,
    register,
    run_job_now,
    run_next,
)
from pe_analyst.jobs.worker import work
from pe_analyst.main import app, fail_interrupted_analyses

Factory = Callable[[], Session]

# What the test job kinds did, so tests can assert on it.
CALLS: list[tuple[str, Any]] = []


def _ok(payload: dict[str, Any], factory: Factory, settings: Settings) -> None:
    CALLS.append(("run", payload))


def _boom(payload: dict[str, Any], factory: Factory, settings: Settings) -> None:
    CALLS.append(("run", payload))
    raise ConnectionError("database went away")


def _gave_up(payload: dict[str, Any], error: str, factory: Factory) -> None:
    CALLS.append(("gave_up", error))


register(JobKind("test_ok", _ok, _gave_up))
register(JobKind("test_boom", _boom, _gave_up, max_attempts=2))


@pytest.fixture(autouse=True)
def _reset_calls() -> None:
    CALLS.clear()


def _enqueue(factory: Factory, kind: str, max_attempts: int = 3) -> str:
    with factory() as session:
        job = JobQueue(session).enqueue(
            kind, {"n": 1}, organization_id=None, max_attempts=max_attempts
        )
        session.commit()
        return job.id


def _job(factory: Factory, job_id: str) -> JobModel:
    with factory() as session:
        job = session.get(JobModel, job_id)
        assert job is not None
        session.expunge(job)
        return job


def _make_runnable(factory: Factory, job_id: str) -> None:
    """Skip the retry backoff."""

    with factory() as session:
        session.execute(
            update(JobModel)
            .where(JobModel.id == job_id)
            .values(run_after=datetime.now(UTC) - timedelta(seconds=1))
        )
        session.commit()


# ---------------------------------------------------------------------------
# Queue state machine
# ---------------------------------------------------------------------------


def test_a_job_runs_once_and_succeeds(app_db: Factory, test_settings: Settings) -> None:
    job_id = _enqueue(app_db, "test_ok")

    assert run_next(app_db, test_settings, "w1") is True
    assert run_next(app_db, test_settings, "w1") is False

    job = _job(app_db, job_id)
    assert (job.status, job.attempts, job.locked_by) == ("succeeded", 1, None)
    assert job.finished_at is not None
    assert CALLS == [("run", {"n": 1})]


def test_a_failing_job_backs_off_retries_then_gives_up(
    app_db: Factory, test_settings: Settings
) -> None:
    job_id = _enqueue(app_db, "test_boom", max_attempts=2)

    assert run_next(app_db, test_settings, "w1") is True
    first = _job(app_db, job_id)
    assert first.status == "queued"
    assert "database went away" in (first.last_error or "")
    # Backing off: not runnable yet.
    assert run_next(app_db, test_settings, "w1") is False

    _make_runnable(app_db, job_id)
    assert run_next(app_db, test_settings, "w1") is True

    job = _job(app_db, job_id)
    assert (job.status, job.attempts) == ("failed", 2)
    assert CALLS[-1][0] == "gave_up"
    assert [call[0] for call in CALLS].count("gave_up") == 1


def test_an_unknown_kind_fails_at_once(app_db: Factory, test_settings: Settings) -> None:
    job_id = _enqueue(app_db, "no_such_kind")

    run_next(app_db, test_settings, "w1")

    job = _job(app_db, job_id)
    assert job.status == "failed"
    assert "Unknown job kind" in (job.last_error or "")


def test_a_job_whose_worker_died_is_retried_then_given_up(
    app_db: Factory, test_settings: Settings
) -> None:
    job_id = _enqueue(app_db, "test_ok", max_attempts=2)
    stale = datetime.now(UTC) - timedelta(seconds=test_settings.job_lock_timeout_seconds + 60)

    def simulate_crash() -> None:
        with app_db() as session:
            JobQueue(session).claim("dead-worker", job_id=job_id)
            session.execute(update(JobModel).where(JobModel.id == job_id).values(locked_at=stale))
            session.commit()

    simulate_crash()
    assert recover_expired(app_db, test_settings) == 1
    assert _job(app_db, job_id).status == "queued"

    _make_runnable(app_db, job_id)
    simulate_crash()
    assert recover_expired(app_db, test_settings) == 1
    job = _job(app_db, job_id)
    assert job.status == "failed"
    assert "lock expired" in (job.last_error or "")
    assert CALLS == [("gave_up", job.last_error)]


def test_a_live_lock_is_not_recovered(app_db: Factory, test_settings: Settings) -> None:
    job_id = _enqueue(app_db, "test_ok")
    with app_db() as session:
        JobQueue(session).claim("busy-worker", job_id=job_id)

    assert recover_expired(app_db, test_settings) == 0
    assert _job(app_db, job_id).status == "running"


def test_the_result_of_a_taken_over_job_is_dropped(
    app_db: Factory, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = _enqueue(app_db, "test_ok")

    def hijack(payload: dict[str, Any], factory: Factory, settings: Settings) -> None:
        # While this worker runs, its lock expires and another worker claims the job.
        with factory() as session:
            session.execute(
                update(JobModel).where(JobModel.id == job_id).values(locked_by="other-worker")
            )
            session.commit()

    register(JobKind("test_ok", hijack, _gave_up))
    try:
        run_next(app_db, test_settings, "w1")
    finally:
        register(JobKind("test_ok", _ok, _gave_up))

    job = _job(app_db, job_id)
    assert (job.status, job.locked_by) == ("running", "other-worker")


def test_inline_startup_abandons_what_a_previous_process_left(app_db: Factory) -> None:
    job_id = _enqueue(app_db, "test_ok")

    assert abandon_unfinished(app_db, "server restarted") == 1

    job = _job(app_db, job_id)
    assert (job.status, job.last_error) == ("failed", "server restarted")
    assert CALLS == [("gave_up", "server restarted")]


# ---------------------------------------------------------------------------
# Analysis runs on the queue
# ---------------------------------------------------------------------------


@pytest.fixture
def worker_mode_client(test_settings: Settings, app_db: Factory) -> Iterator[TestClient]:
    settings = test_settings.model_copy(update={"job_runner": "worker"})
    with app_db() as session:
        session.add(OrganizationModel(id=ORG, name="Acme Capital"))
        session.add(UserModel(id=ALICE.id, email=ALICE.email, hashed_password="x"))
        session.add(OrganizationMemberModel(organization_id=ORG, user_id=ALICE.id, role="member"))
        session.commit()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_narrator] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: ALICE
    try:
        yield TestClient(app)
    finally:
        for dependency in (get_settings, get_narrator, get_current_user):
            app.dependency_overrides.pop(dependency, None)


def test_in_worker_mode_the_api_queues_and_the_worker_runs(
    worker_mode_client: TestClient, app_db: Factory, test_settings: Settings
) -> None:
    started = worker_mode_client.post("/api/v1/deals/analyses", json=_request_body())
    analysis_id = started.json()["id"]

    pending = worker_mode_client.get(f"/api/v1/deals/analyses/{analysis_id}").json()
    assert pending["status"] == "pending"

    assert work(app_db, test_settings, max_jobs=10) == 1

    done = worker_mode_client.get(f"/api/v1/deals/analyses/{analysis_id}").json()
    assert done["status"] == "completed"
    assert done["report"]["run_id"] == analysis_id


def test_a_queued_run_fails_cleanly_if_its_analyst_left_the_organization(
    worker_mode_client: TestClient, app_db: Factory, test_settings: Settings
) -> None:
    analysis_id = worker_mode_client.post(
        "/api/v1/deals/analyses", json=_request_body()
    ).json()["id"]
    with app_db() as session:
        session.execute(delete(OrganizationMemberModel))
        session.commit()

    work(app_db, test_settings, max_jobs=10)

    with app_db() as session:
        analysis = session.get(DealAnalysisModel, analysis_id)
        assert analysis is not None
        assert analysis.status == "failed"
        assert "no longer in the organization" in (analysis.error or "")


def test_inline_restart_fails_the_queued_analysis(
    worker_mode_client: TestClient,
    app_db: Factory,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis_id = worker_mode_client.post(
        "/api/v1/deals/analyses", json=_request_body()
    ).json()["id"]
    import pe_analyst.main as main

    monkeypatch.setattr(main, "settings", test_settings)  # job_runner == "inline"
    monkeypatch.setattr(main, "get_engine", lambda settings: _engine_of(app_db))

    fail_interrupted_analyses()

    with app_db() as session:
        analysis = session.get(DealAnalysisModel, analysis_id)
        assert analysis is not None
        assert analysis.status == "failed"
        assert "restarted" in (analysis.error or "")
    assert not run_job_now(
        _only_job_id(app_db), app_db, test_settings
    ), "an abandoned job must not run again"


def _engine_of(factory: Factory) -> Any:
    with factory() as session:
        return session.get_bind()


def _only_job_id(factory: Factory) -> str:
    with factory() as session:
        jobs = session.query(JobModel).all()
        assert len(jobs) == 1
        return jobs[0].id
