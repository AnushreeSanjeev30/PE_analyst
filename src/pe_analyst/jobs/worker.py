"""The worker process. Run with ``python -m pe_analyst.jobs.worker`` (or ``pe-analyst-worker``).

Use it with ``JOB_RUNNER=worker``. Several workers can run side by side; ``SKIP LOCKED``
gives each job to exactly one of them. Stop with Ctrl+C or SIGTERM: the current job is
finished first.
"""

from __future__ import annotations

import signal
import time
from types import FrameType

from sqlalchemy.orm import Session

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.core.logging import configure_logging, get_logger
from pe_analyst.db.session import SessionFactory, get_engine

from .runner import recover_expired, run_next, worker_id

logger = get_logger(__name__)


class _Stop:
    requested = False

    def __call__(self, signum: int, frame: FrameType | None) -> None:
        logger.info("Stop requested; finishing the current job")
        self.requested = True


def work(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    stop: _Stop | None = None,
    max_jobs: int | None = None,
) -> int:
    """Process jobs until stopped, or until ``max_jobs`` have run or none is left (when
    ``max_jobs`` is set). Returns how many jobs ran."""

    stop = stop or _Stop()
    worker = worker_id()
    ran = 0
    while not stop.requested and (max_jobs is None or ran < max_jobs):
        recovered = recover_expired(session_factory, settings)
        if recovered:
            logger.warning("Recovered %d jobs whose worker had stopped", recovered)
        if run_next(session_factory, settings, worker):
            ran += 1
        elif max_jobs is not None:
            break
        else:
            time.sleep(settings.job_poll_interval_seconds)
    return ran


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    if settings.job_runner != "worker":
        logger.warning(
            "JOB_RUNNER is %r, so the API also runs jobs itself; set JOB_RUNNER=worker",
            settings.job_runner,
        )
    engine = get_engine(settings)
    stop = _Stop()
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    logger.info("Worker %s started", worker_id())
    work(lambda: Session(engine), settings, stop=stop)
    logger.info("Worker %s stopped", worker_id())


if __name__ == "__main__":
    main()
