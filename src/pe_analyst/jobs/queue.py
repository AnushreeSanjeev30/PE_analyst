"""The Postgres-backed job queue: enqueue, claim, finish, retry, recover.

State machine::

    queued --claim--> running --complete--> succeeded
                         |
                         +--fail / lock expired--> queued (attempts left, after a backoff)
                                                 \\-> failed  (out of attempts)

``enqueue`` only adds the row to the caller's session. The caller commits it together with the
record the job works on (an analysis, a document), so a job never exists without its subject
and vice versa.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.db.models import JobModel

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"

# Retry n waits BACKOFF_BASE * 2**(n-1): 30s, 60s, 120s, ...
BACKOFF_BASE = timedelta(seconds=30)
# Long enough to diagnose a failure from the job row alone, short enough for a log line.
_MAX_ERROR_LENGTH = 4000


def _now() -> datetime:
    return datetime.now(UTC)


class JobQueue:
    def __init__(self, session: Session) -> None:
        self.session = session

    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        organization_id: str | None,
        max_attempts: int = 3,
    ) -> JobModel:
        job = JobModel(
            kind=kind,
            payload=payload,
            organization_id=organization_id,
            status=STATUS_QUEUED,
            attempts=0,
            max_attempts=max_attempts,
            run_after=_now(),
        )
        self.session.add(job)
        self.session.flush()
        return job

    def claim(self, worker_id: str, job_id: str | None = None) -> JobModel | None:
        """Lock and start the oldest runnable job (or the named one). None when there is none.

        ``SKIP LOCKED`` makes concurrent workers pass over rows another worker is claiming
        instead of waiting on them. SQLite ignores the clause; it is only used single-process.
        """

        statement = (
            select(JobModel)
            .where(JobModel.status == STATUS_QUEUED, JobModel.run_after <= _now())
            .order_by(JobModel.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job_id is not None:
            statement = statement.where(JobModel.id == job_id)
        job = self.session.execute(statement).scalar_one_or_none()
        if job is None:
            self.session.rollback()
            return None
        job.status = STATUS_RUNNING
        job.attempts += 1
        job.locked_by = worker_id
        job.locked_at = _now()
        self.session.commit()
        return job

    def complete(self, job: JobModel) -> None:
        job.status = STATUS_SUCCEEDED
        job.finished_at = _now()
        job.locked_by = None
        self.session.commit()

    def fail(self, job: JobModel, error: str) -> bool:
        """Record a failed attempt. Returns True when the job will be retried, False when it
        is out of attempts and has failed for good."""

        job.last_error = error[:_MAX_ERROR_LENGTH]
        job.locked_by = None
        job.locked_at = None
        retry = job.attempts < job.max_attempts
        if retry:
            job.status = STATUS_QUEUED
            job.run_after = _now() + BACKOFF_BASE * 2 ** (job.attempts - 1)
        else:
            job.status = STATUS_FAILED
            job.finished_at = _now()
        self.session.commit()
        return retry

    def expired(self, lock_timeout: timedelta) -> list[JobModel]:
        """Running jobs whose lock is older than ``lock_timeout``: their worker is presumed
        dead. Locked so two workers don't recover the same job."""

        statement = (
            select(JobModel)
            .where(
                JobModel.status == STATUS_RUNNING,
                JobModel.locked_at < _now() - lock_timeout,
            )
            .with_for_update(skip_locked=True)
        )
        return list(self.session.execute(statement).scalars())

    def unfinished(self) -> list[JobModel]:
        statement = select(JobModel).where(
            JobModel.status.in_((STATUS_QUEUED, STATUS_RUNNING))
        )
        return list(self.session.execute(statement).scalars())


__all__ = [
    "BACKOFF_BASE",
    "STATUS_FAILED",
    "STATUS_QUEUED",
    "STATUS_RUNNING",
    "STATUS_SUCCEEDED",
    "JobQueue",
]
