"""Uploading and processing documents.

``accept_upload`` runs in the request and does the fast part: it checks the format by content,
hashes the file, returns an existing readable copy instead of a duplicate, stores the original,
records the document as ``queued`` and queues a ``document_processing`` job, all in one
transaction.

The job does the slow part: extract, classify, save the report, index it for search, and set
the document to ``processed`` (or ``failed`` with the reason).

Document status: queued -> processing -> processed | failed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings
from pe_analyst.core.logging import get_logger
from pe_analyst.db.models import DocumentModel
from pe_analyst.db.session import SessionFactory
from pe_analyst.evidence.adjustments import build_bridges
from pe_analyst.evidence.bridge import has_bridges, save_bridges
from pe_analyst.evidence.builder import build_facts
from pe_analyst.evidence.reconciliation import reconcile_deals
from pe_analyst.evidence.repository import FactRepository
from pe_analyst.jobs.queue import JobQueue
from pe_analyst.jobs.runner import JobKind, register
from pe_analyst.rag.retrieval import build_retrieval_service
from pe_analyst.storage import ObjectNotFoundError, build_storage, document_key

from .classification import classify
from .extraction import ExtractionStore
from .processors import (
    DocumentProcessor,
    ProcessingError,
    processor_for,
    processor_named,
    supported_extensions,
)
from .repository import DocumentRepository
from .schemas import DocumentIntelligenceReport
from .storage import DocumentReportStore

logger = get_logger(__name__)

STATUS_QUEUED = "queued"
STATUS_PROCESSING = "processing"
STATUS_PROCESSED = "processed"
STATUS_FAILED = "failed"


class UploadRejectedError(ValueError):
    """The upload is unusable as sent. ``status_code`` is the HTTP status to answer with."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True)
class UploadOutcome:
    document: DocumentModel
    # None when ``duplicate`` (nothing was queued).
    job_id: str | None
    duplicate: bool


def _now() -> datetime:
    return datetime.now(UTC)


def accept_upload(
    session: Session,
    settings: Settings,
    user: UserPublic,
    *,
    file_name: str,
    data: bytes,
    deal_room_id: str | None = None,
    replaces: DocumentModel | None = None,
) -> UploadOutcome:
    """Store an upload and queue its processing. The caller has checked access to
    ``deal_room_id`` and that ``user`` may replace ``replaces``."""

    name = Path(file_name or "document").name
    if not data:
        raise UploadRejectedError(400, "Uploaded file is empty.")
    processor = processor_for(name, data[:1024])
    if processor is None:
        raise UploadRejectedError(
            415,
            "Unsupported file. Accepted: " + ", ".join(supported_extensions())
            + " (checked by content, so the extension must match the file).",
        )

    repository = DocumentRepository(session)
    digest = hashlib.sha256(data).hexdigest()
    existing = repository.find_duplicate(digest, user)
    if existing is not None:
        return UploadOutcome(existing, None, duplicate=True)

    organization_id = user.require_organization()
    document_id = str(uuid4())
    if replaces is not None:
        family_id, version = replaces.family_id, repository.next_version(replaces.family_id)
        deal_room_id = deal_room_id or replaces.deal_room_id
    else:
        family_id, version = document_id, 1
    key = document_key(organization_id, document_id)

    storage = build_storage(settings)
    media_type = processor.media_type_for(data[:16])
    storage.put(key, data, media_type)
    try:
        document = DocumentModel(
            id=document_id,
            family_id=family_id,
            version=version,
            organization_id=organization_id,
            owner_id=user.id,
            file_name=name,
            page_count=0,
            deal_room_id=deal_room_id,
            sha256=digest,
            mime_type=media_type,
            size_bytes=len(data),
            storage_key=key,
            status=STATUS_QUEUED,
            processor=processor.name,
        )
        session.add(document)
        details: dict[str, Any] = {"file_name": name, "version": version}
        if replaces is not None:
            details["replaces"] = replaces.id
        ActivityRepository(session).record(
            user, "document.uploaded", "document", document_id,
            deal_room_id=deal_room_id, details=details,
        )
        job = JobQueue(session).enqueue(
            DOCUMENT_JOB.name,
            {"document_id": document_id},
            organization_id=organization_id,
            max_attempts=DOCUMENT_JOB.max_attempts,
        )
        session.commit()
    except Exception:
        session.rollback()
        storage.delete(key)  # don't leave an original no row points to
        raise
    session.refresh(document)
    return UploadOutcome(document, job.id, duplicate=False)


# ---------------------------------------------------------------------------
# The processing job
# ---------------------------------------------------------------------------


def _fail(
    session_factory: SessionFactory, document_id: str, error: str, *, actor_id: str | None
) -> None:
    with session_factory() as session:
        document = session.get(DocumentModel, document_id)
        if document is None or document.status == STATUS_PROCESSED:
            return
        document.status = STATUS_FAILED
        document.error = error
        ActivityRepository(session).record_for(
            document.organization_id, actor_id, "document.processing_failed", "document",
            document.id, deal_room_id=document.deal_room_id, details={"error": error},
        )
        session.commit()


def _process_document(
    payload: dict[str, Any], session_factory: SessionFactory, settings: Settings
) -> None:
    document_id = str(payload["document_id"])
    with session_factory() as session:
        document = session.get(DocumentModel, document_id)
        if document is None or document.status == STATUS_PROCESSED:
            return  # deleted meanwhile, or finished by an earlier attempt
        document.status = STATUS_PROCESSING
        document.error = None
        session.commit()
        key, name, processor_name = document.storage_key, document.file_name, document.processor

    processor: DocumentProcessor | None = processor_named(processor_name)
    if processor is None:
        _fail(session_factory, document_id, f"No processor named {processor_name!r}", actor_id=None)
        return

    storage = build_storage(settings)
    try:
        # StorageError (backend unreachable) propagates: the job is retried.
        with storage.local_copy(key, suffix=Path(name).suffix) as path:
            output = processor.process(path, name, document_id)
            if output.extraction.format == "pdf":
                # The search index reads PDFs itself; other formats are searchable once their
                # text blocks are indexed (later phase).
                try:
                    build_retrieval_service(settings).ingest_document(path, document_id)
                except Exception as error:  # noqa: BLE001 - indexing never fails processing
                    logger.warning("Search indexing failed for document %s: %s", document_id, error)
    except ObjectNotFoundError:
        _fail(session_factory, document_id, "The stored original is missing.", actor_id=None)
        return
    except ProcessingError as error:
        _fail(session_factory, document_id, str(error), actor_id=None)
        return

    classification = classify(output.pages, name)
    output.result.document_id = UUID(document_id)
    report = DocumentIntelligenceReport.from_result(output.result)
    DocumentReportStore.save(report, settings)
    ExtractionStore.save(output.extraction, settings)

    with session_factory() as session:
        document = session.get(DocumentModel, document_id)
        if document is None:
            return
        document.status = STATUS_PROCESSED
        document.page_count = output.page_count
        document.processor = processor.name
        document.processor_version = processor.version
        document.processed_at = _now()
        if document.classification_method != "analyst":  # never overwrite the analyst
            document.document_type = classification.document_type
            document.classification_method = "rules"
        document.classification = classification.as_dict()
        # Canonical facts (Phase 3), built once per document version, then the deal's
        # cross-document reconciliation (Phase 5), in the same transaction.
        facts = FactRepository(session)
        built = build_facts(output.extraction, document.document_type)
        fact_count = 0
        if not facts.has_facts(document.id):
            fact_count = facts.save(document, built.facts, processor.version)
        # Management EBITDA bridges and their adjustments (Phase 6).
        session.flush()
        adjustment_count = 0
        if not has_bridges(session, document.id):
            adjustment_count = save_bridges(session, document, build_bridges(output.extraction))
        session.flush()
        reconcile_deals(session, {document.deal_room_id})
        ActivityRepository(session).record_for(
            document.organization_id, None, "document.processed", "document", document.id,
            deal_room_id=document.deal_room_id,
            details={
                "document_type": document.document_type,
                "pages": output.page_count,
                "warnings": len(report.warnings),
                "facts": fact_count,
                "adjustments": adjustment_count,
            },
        )
        session.commit()
    logger.info(
        "Processed document %s (%s, %d pages, %s)",
        document_id, name, output.page_count, classification.document_type,
    )


def _give_up_on_document(
    payload: dict[str, Any], error: str, session_factory: SessionFactory
) -> None:
    _fail(
        session_factory,
        str(payload["document_id"]),
        f"Processing could not be completed: {error}. Upload the document again.",
        actor_id=None,
    )


DOCUMENT_JOB = register(
    JobKind(
        name="document_processing",
        run=_process_document,
        on_give_up=_give_up_on_document,
        # Bad files are marked failed without raising; retries cover storage or database
        # outages.
        max_attempts=3,
    )
)


__all__ = [
    "DOCUMENT_JOB",
    "STATUS_FAILED",
    "STATUS_PROCESSED",
    "STATUS_PROCESSING",
    "STATUS_QUEUED",
    "UploadOutcome",
    "UploadRejectedError",
    "accept_upload",
]
