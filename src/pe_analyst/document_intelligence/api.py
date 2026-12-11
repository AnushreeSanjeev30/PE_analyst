"""Upload, list, fetch and open deal documents (annual reports, CIMs, ...).

Two ways to upload:

* ``POST /documents``: stores the file, queues processing and answers ``202`` at once with
  the document's status (or ``200`` with the existing document when the same content was
  already uploaded). Poll ``GET /documents/{id}/status`` until ``processed`` or ``failed``.
* ``POST /documents/upload`` (deprecated, kept for scripts): the same, but waits for
  processing and returns the extracted report, as it always has.
"""

from __future__ import annotations

import time

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.dependencies import get_current_user
from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings, get_settings
from pe_analyst.core.logging import get_logger
from pe_analyst.db.models import DocumentModel
from pe_analyst.db.session import SessionFactory, get_db_session, get_session_factory
from pe_analyst.deal_rooms.repository import DealRoomRepository
from pe_analyst.jobs.runner import run_job_now
from pe_analyst.storage import ObjectNotFoundError, StorageError, build_storage

from .agent_inputs import display_name
from .classification import DOCUMENT_TYPES
from .extraction import ExtractionStore, ProcessedDocument
from .ingestion import (
    STATUS_FAILED,
    STATUS_PROCESSED,
    UploadOutcome,
    UploadRejectedError,
    accept_upload,
)
from .repository import DocumentRepository
from .schemas import (
    DocumentClassificationUpdate,
    DocumentIntelligenceReport,
    DocumentStatus,
    DocumentSummary,
)
from .storage import DocumentReportStore

router = APIRouter(prefix="/documents", tags=["document-intelligence"])
logger = get_logger(__name__)

# How long the deprecated synchronous upload waits when a worker, not the request, picked up
# the processing job.
_SYNC_WAIT_SECONDS = 300


class DealRoomAssignment(BaseModel):
    # ``None`` takes the document out of its deal room and makes it private again.
    deal_room_id: str | None = None


def _require_room(room_id: str, user: UserPublic, session: Session) -> None:
    if DealRoomRepository(session).get(room_id, user) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No deal found with id {room_id}")


def _not_found(document_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"No document found with id {document_id}")


def _document_or_404(document_id: str, user: UserPublic, session: Session) -> DocumentModel:
    document = DocumentRepository(session).get(document_id, user)
    if document is None:
        raise _not_found(document_id)
    return document


def _status(document: DocumentModel, *, duplicate: bool = False) -> DocumentStatus:
    return DocumentStatus(
        document_id=document.id,
        file_name=display_name(document.file_name),
        status=document.status,
        error=document.error,
        duplicate=duplicate,
        version=document.version,
        family_id=document.family_id,
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
        page_count=document.page_count,
        document_type=document.document_type,
        classification_method=document.classification_method,
        classification=document.classification,
        deal_room_id=document.deal_room_id,
        uploaded_at=document.created_at,
        processed_at=document.processed_at,
    )


def _summary(document: DocumentModel, settings: Settings) -> DocumentSummary:
    report = (
        DocumentReportStore.load(document.id, settings)
        if document.status == STATUS_PROCESSED
        else None
    )
    return DocumentSummary(
        document_id=document.id,
        file_name=document.file_name,
        display_name=display_name(document.file_name),
        page_count=document.page_count if report is None else report.page_count,
        risk_factor_count=len(report.risk_factors) if report else 0,
        warning_count=len(report.warnings) if report else 0,
        deal_room_id=document.deal_room_id,
        uploaded_at=document.created_at,
        status=document.status,
        error=document.error,
        document_type=document.document_type,
        version=document.version,
        family_id=document.family_id,
    )


def _accept(
    file: UploadFile,
    deal_room_id: str | None,
    replaces_document_id: str | None,
    settings: Settings,
    session: Session,
    user: UserPublic,
) -> UploadOutcome:
    """Shared by both upload routes: check access and size, then store and queue."""

    if deal_room_id:
        _require_room(deal_room_id, user, session)
    replaces = None
    if replaces_document_id:
        replaces = _document_or_404(replaces_document_id, user, session)
        if not DocumentRepository.can_move(replaces, user):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Only the person who uploaded a document can upload a new version of it",
            )

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    # Read one byte past the limit so an oversized upload is never held in memory whole.
    payload = file.file.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"File exceeds the {settings.max_upload_size_mb}MB upload limit.",
        )
    try:
        return accept_upload(
            session,
            settings,
            user,
            file_name=file.filename or "",
            data=payload,
            deal_room_id=deal_room_id or None,
            replaces=replaces,
        )
    except UploadRejectedError as error:
        raise HTTPException(error.status_code, str(error)) from error
    except StorageError as error:
        logger.error("Could not store upload: %s", error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Document storage is unavailable; try again."
        ) from error


@router.post(
    "",
    response_model=DocumentStatus,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a deal document; it is processed in the background",
    responses={200: {"description": "Same content already uploaded; that document is returned"}},
)
def create_document(
    file: UploadFile,
    response: Response,
    background_tasks: BackgroundTasks,
    deal_room_id: str | None = Form(default=None),  # noqa: B008
    replaces_document_id: str | None = Form(default=None),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    session_factory: SessionFactory = Depends(get_session_factory),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentStatus:
    """``deal_room_id`` files the document in a deal (shared with its team); without it the
    document is private to you. ``replaces_document_id`` uploads a new version of a document
    you uploaded: it joins that document's version history and its deal."""

    outcome = _accept(
        file, deal_room_id, replaces_document_id, settings, session, current_user
    )
    if outcome.duplicate:
        response.status_code = status.HTTP_200_OK
    elif outcome.job_id and settings.job_runner == "inline":
        background_tasks.add_task(run_job_now, outcome.job_id, session_factory, settings)
    return _status(outcome.document, duplicate=outcome.duplicate)


@router.post(
    "/upload",
    response_model=DocumentIntelligenceReport,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a deal document and wait for its report (deprecated: use POST /documents)",
    deprecated=True,
)
def upload_document(
    file: UploadFile,
    deal_room_id: str | None = Form(default=None),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    session_factory: SessionFactory = Depends(get_session_factory),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentIntelligenceReport:
    """Upload and return the extracted report once processing finishes. Extraction failures
    answer 422, as before."""

    outcome = _accept(file, deal_room_id, None, settings, session, current_user)
    document_id = outcome.document.id
    if outcome.job_id and not run_job_now(outcome.job_id, session_factory, settings):
        # A worker claimed the job first; wait for it.
        deadline = time.monotonic() + _SYNC_WAIT_SECONDS
        while time.monotonic() < deadline:
            session.expire_all()
            if session.get(DocumentModel, document_id).status in (  # type: ignore[union-attr]
                STATUS_PROCESSED,
                STATUS_FAILED,
            ):
                break
            time.sleep(0.5)
    session.expire_all()
    document = session.get(DocumentModel, document_id)
    if document is None or document.status != STATUS_PROCESSED:
        detail = (document.error if document else None) or "Processing did not finish in time."
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail)
    report = DocumentReportStore.load(document_id, settings)
    if report is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The report was not saved.")
    return report


@router.get(
    "",
    response_model=list[DocumentSummary],
    summary="List the documents the caller may read, most recently uploaded first",
)
def list_documents(
    deal_room_id: str | None = None,
    include_superseded: bool = False,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[DocumentSummary]:
    """Own documents plus those filed in the caller's deal rooms, in every processing state.
    ``deal_room_id`` narrows the list to one deal. Older versions of a document are left out
    unless ``include_superseded`` is true."""

    if deal_room_id:
        _require_room(deal_room_id, current_user, session)
    rows = DocumentRepository(session).visible(
        current_user, deal_room_id=deal_room_id, latest_only=not include_superseded
    )
    return [_summary(row, settings) for row in rows]


@router.get(
    "/{document_id}",
    response_model=DocumentIntelligenceReport,
    summary="Fetch a processed document's extraction report",
    responses={409: {"description": "The document has not finished processing, or failed"}},
)
def get_document(
    document_id: str,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentIntelligenceReport:
    document = _document_or_404(document_id, current_user, session)
    if document.status != STATUS_PROCESSED:
        reason = f": {document.error}" if document.error else ""
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"The document is {document.status}{reason}"
        )
    report = DocumentReportStore.load(document_id, settings)
    if report is None:
        raise _not_found(document_id)
    return report


@router.get(
    "/{document_id}/extraction",
    response_model=ProcessedDocument,
    summary="Everything read from the document, each item with its exact source location",
    responses={409: {"description": "The document has not finished processing, or failed"}},
)
def get_document_extraction(
    document_id: str,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> ProcessedDocument:
    """Text blocks, tables and cells (with formulas and saved values kept apart), sheet
    structure, and the unit and period hints the file states. Not yet financial facts: those
    are built from this in the evidence layer."""

    document = _document_or_404(document_id, current_user, session)
    if document.status != STATUS_PROCESSED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The document is {document.status}")
    extraction = ExtractionStore.load(document_id, settings)
    if extraction is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "This document was processed before extractions were kept. Upload it again.",
        )
    return extraction


@router.get(
    "/{document_id}/status",
    response_model=DocumentStatus,
    summary="Processing status and classification of a document",
)
def get_document_status(
    document_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentStatus:
    return _status(_document_or_404(document_id, current_user, session))


@router.get(
    "/{document_id}/versions",
    response_model=list[DocumentStatus],
    summary="Every version of this document that you may read, newest first",
)
def list_document_versions(
    document_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[DocumentStatus]:
    document = _document_or_404(document_id, current_user, session)
    return [
        _status(version)
        for version in DocumentRepository(session).versions(document, current_user)
    ]


@router.put(
    "/{document_id}/classification",
    response_model=DocumentStatus,
    summary="Correct the document type; the analyst's choice is never overwritten",
)
def set_document_classification(
    document_id: str,
    payload: DocumentClassificationUpdate,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentStatus:
    document = _document_or_404(document_id, current_user, session)
    if not DocumentRepository.can_move(document, current_user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the person who uploaded a document can change its type",
        )
    if payload.document_type not in DOCUMENT_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"document_type must be one of: {', '.join(DOCUMENT_TYPES)}",
        )
    previous = document.document_type
    document.document_type = payload.document_type
    document.classification_method = "analyst"
    ActivityRepository(session).record(
        current_user, "document.reclassified", "document", document.id,
        deal_room_id=document.deal_room_id,
        details={"from": previous, "to": payload.document_type},
    )
    session.commit()
    session.refresh(document)
    return _status(document)


@router.get(
    "/{document_id}/file",
    summary="Download the original file, so a citation can be opened at its page",
    response_class=Response,
)
def get_document_file(
    document_id: str,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> Response:
    """Streams the original through the API after the access check. No storage URL is ever
    handed out, so a link cannot be shared around the check."""

    document = _document_or_404(document_id, current_user, session)
    try:
        data = build_storage(settings).get(document.storage_key)
    except ObjectNotFoundError as error:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "The original file is no longer stored. Upload the document again to view it.",
        ) from error
    except StorageError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Document storage is unavailable; try again."
        ) from error
    name = display_name(document.file_name).replace('"', "")
    return Response(
        content=data,
        media_type=document.mime_type or "application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{name}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.put(
    "/{document_id}/deal-room",
    response_model=DocumentSummary,
    summary="File a document in a deal room (sharing it with that team), or remove it",
)
def assign_deal_room(
    document_id: str,
    payload: DealRoomAssignment,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DocumentSummary:
    repository = DocumentRepository(session)
    row = _document_or_404(document_id, current_user, session)
    if not repository.can_move(row, current_user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only the person who uploaded a document can move it"
        )
    if payload.deal_room_id:
        _require_room(payload.deal_room_id, current_user, session)
    repository.file_in_room(row, payload.deal_room_id or None, current_user)
    return _summary(row, settings)


__all__ = ["router"]
