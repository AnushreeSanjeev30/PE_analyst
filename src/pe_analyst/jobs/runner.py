"""Executing jobs: the code shared by inline mode and the worker process.

A job kind is registered with a ``run`` function and an ``on_give_up`` function. ``run`` does
the work and raises on failures worth retrying (a lost database connection, a killed
process). Failures that a retry cannot fix, such as an engine error on bad inputs, should be
recorded on the job's subject by ``run`` itself, not raised. ``on_give_up`` runs once a job is
out of attempts, so its subject is never left looking unfinished.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pe_analyst.core.config import Settings
from pe_analyst.core.logging import get_logger
from pe_analyst.db.models import JobModel
from pe_analyst.db.session import SessionFactory

from .queue import STATUS_RUNNING, JobQueue

logger = get_logger(__name__)

JobRun = Callable[[dict[str, Any], SessionFactory, Settings], None]
JobGiveUp = Callable[[dict[str, Any], str, SessionFactory], None]


@dataclass(frozen=True, slots=True)
class JobKind:
    name: str
    run: JobRun
    on_give_up: JobGiveUp
    max_attempts: int = 3


_KINDS: dict[str, JobKind] = {}


def register(kind: JobKind) -> JobKind:
    _KINDS[kind.name] = kind
    return kind


def _kind(name: str) -> JobKind | None:
    # Job kinds register themselves when their module is imported; import them here so a
    # worker process that has imported nothing else still knows every kind.
    from . import kinds  # noqa: F401

    return _KINDS.get(name)


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _execute(
    job_id: str, session_factory: SessionFactory, settings: Settings, worker: str
) -> None:
    """Run a job this worker has just claimed and record the outcome."""

    with session_factory() as session:
        job = session.get(JobModel, job_id)
        assert job is not None
        name, payload = job.kind, dict(job.payload)

    kind = _kind(name)
    error: str | None = None
    if kind is None:
        error = f"Unknown job kind {name!r}"
    else:
        try:
            kind.run(payload, session_factory, settings)
        except Exception as exc:  # noqa: BLE001 - recorded on the job and maybe retried
            logger.exception("Job %s (%s) failed", job_id, name)
            error = f"{type(exc).__name__}: {exc}"

    with session_factory() as session:
        job = session.get(JobModel, job_id)
        # The lock expired and another worker took the job over: its result wins.
        if job is None or job.status != STATUS_RUNNING or job.locked_by != worker:
            logger.warning("Job %s was taken over while running; dropping this result", job_id)
            return
        queue = JobQueue(session)
        if error is None:
            queue.complete(job)
            return
        if kind is None:
            job.attempts = job.max_attempts
        if not queue.fail(job, error) and kind is not None:
            kind.on_give_up(payload, error, session_factory)


def run_job_now(job_id: str, session_factory: SessionFactory, settings: Settings) -> bool:
    """Inline mode: run this specific job now, if it is still queued. Returns whether it ran."""

    worker = worker_id()
    with session_factory() as session:
        if JobQueue(session).claim(worker, job_id=job_id) is None:
            return False
    _execute(job_id, session_factory, settings, worker)
    return True


def run_next(session_factory: SessionFactory, settings: Settings, worker: str) -> bool:
    """Worker mode: run the oldest runnable job. Returns False when there was nothing to do."""

    with session_factory() as session:
        job = JobQueue(session).claim(worker)
        if job is None:
            return False
        job_id = job.id
    _execute(job_id, session_factory, settings, worker)
    return True


def recover_expired(session_factory: SessionFactory, settings: Settings) -> int:
    """Retry (or give up on) running jobs whose worker is presumed dead. Returns the count."""

    timeout = timedelta(seconds=settings.job_lock_timeout_seconds)
    gave_up: list[tuple[JobKind, dict[str, Any], str]] = []
    with session_factory() as session:
        queue = JobQueue(session)
        expired = queue.expired(timeout)
        for job in expired:
            error = f"Worker {job.locked_by} stopped before finishing (lock expired)"
            name, payload = job.kind, dict(job.payload)
            if not queue.fail(job, error):
                kind = _kind(name)
                if kind is not None:
                    gave_up.append((kind, payload, error))
        session.commit()
    for kind, payload, error in gave_up:
        kind.on_give_up(payload, error, session_factory)
    return len(expired)


def abandon_unfinished(session_factory: SessionFactory, reason: str) -> int:
    """Inline mode, at startup: nothing will ever run jobs a previous process left behind, so
    fail them and their subjects. Returns the count."""

    abandoned: list[tuple[JobKind | None, dict[str, Any]]] = []
    with session_factory() as session:
        queue = JobQueue(session)
        for job in queue.unfinished():
            job.attempts = job.max_attempts
            name, payload = job.kind, dict(job.payload)
            queue.fail(job, reason)
            abandoned.append((_kind(name), payload))
    for kind, payload in abandoned:
        if kind is not None:
            kind.on_give_up(payload, reason, session_factory)
    return len(abandoned)


__all__ = [
    "JobKind",
    "abandon_unfinished",
    "recover_expired",
    "register",
    "run_job_now",
    "run_next",
    "worker_id",
]
