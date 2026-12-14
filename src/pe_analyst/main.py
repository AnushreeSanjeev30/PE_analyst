"""FastAPI application entry point. Run with: uvicorn pe_analyst.main:app"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from pe_analyst.auth.api import router as auth_router
from pe_analyst.core.audit_middleware import AuditLoggingMiddleware
from pe_analyst.core.config import get_settings
from pe_analyst.core.logging import configure_logging, get_logger
from pe_analyst.db.session import get_engine
from pe_analyst.deal_rooms.api import router as deal_rooms_router
from pe_analyst.deals.api import router as deals_router
from pe_analyst.deals.repository import DealAnalysisRepository
from pe_analyst.diligence.api import router as diligence_router
from pe_analyst.document_intelligence.api import router as document_intelligence_router
from pe_analyst.evidence.api import router as evidence_router
from pe_analyst.jobs.runner import abandon_unfinished
from pe_analyst.rag.api import router as rag_router
from pe_analyst.storage import S3Storage
from pe_analyst.tenancy.api import router as organizations_router

settings = get_settings()
configure_logging(settings)
logger = get_logger(__name__)


def fail_interrupted_analyses() -> None:
    """Inline job mode only: close out jobs and analyses a previous API process left
    unfinished, so nothing polls forever. In worker mode the worker retries such jobs
    instead, so this does nothing."""

    if settings.job_runner != "inline":
        return
    reason = "The server restarted before this analysis finished. Run it again."
    try:
        engine = get_engine(settings)
        jobs = abandon_unfinished(lambda: Session(engine), reason)
        with Session(engine) as session:
            # Analyses started before runs went through the job queue have no job row.
            analyses = DealAnalysisRepository(session).fail_unfinished(reason)
        if jobs or analyses:
            logger.warning("Failed %d interrupted jobs and %d analyses", jobs, analyses)
    except Exception as error:  # noqa: BLE001 - never block startup on housekeeping
        logger.warning("Could not check for interrupted deal analyses: %s", error)


def prepare_storage() -> None:
    """Create the S3 bucket when configured to (local S3 service). Never blocks startup."""

    if settings.storage_backend != "s3" or not settings.storage_s3_create_bucket:
        return
    try:
        S3Storage(settings).ensure_bucket()
    except Exception as error:  # noqa: BLE001 - uploads will report the problem
        logger.warning("Could not create storage bucket %s: %s", settings.storage_s3_bucket, error)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    prepare_storage()
    fail_interrupted_analyses()
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Lets the frontend read the file name of a downloaded report.
    expose_headers=["Content-Disposition"],
)
app.add_middleware(AuditLoggingMiddleware)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(organizations_router, prefix="/api/v1")
app.include_router(document_intelligence_router, prefix="/api/v1")
app.include_router(evidence_router, prefix="/api/v1")
app.include_router(diligence_router, prefix="/api/v1")
app.include_router(rag_router, prefix="/api/v1")
app.include_router(deals_router, prefix="/api/v1")
app.include_router(deal_rooms_router, prefix="/api/v1")


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}


__all__ = ["app"]
