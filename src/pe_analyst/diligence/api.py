"""Diligence API: the EBITDA bridge (Phase 6), red flags (7), management questions (8),
exports (9) and review metrics (10). Every route is scoped to a deal the caller can open, and
computed only from documents the caller can read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pe_analyst.auth.dependencies import get_current_user
from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.models import DealRoomModel, ManagementQuestionModel
from pe_analyst.db.session import get_db_session
from pe_analyst.deal_rooms.repository import DealRoomRepository
from pe_analyst.deals.export import render, safe_filename
from pe_analyst.evidence.bridge import DealBridge, DecisionError, decide

from . import questions as question_service
from .context import DealContext, load_context
from .exports import build_questions_document, build_screening_report, build_workbook
from .flags import FlagReviewError, RedFlag, evaluate, review_flag
from .review_metrics import ReviewMetrics
from .review_metrics import compute as compute_metrics
from .summary import DealSummary, Overview, deal_summary, overview

router = APIRouter(tags=["diligence"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _deal(deal_room_id: str, user: UserPublic, session: Session) -> DealRoomModel:
    deal = DealRoomRepository(session).get(deal_room_id, user)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No deal found with id {deal_room_id}")
    return deal


def _context(
    deal_room_id: str, user: UserPublic, session: Session, settings: Settings
) -> DealContext:
    return load_context(session, settings, _deal(deal_room_id, user, session), user)


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------


@router.get("/overview", response_model=Overview)
def get_overview(
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> Overview:
    """Every open deal the user can see: totals, stages, progress, what needs attention and
    recent activity."""

    return overview(session, settings, current_user)


@router.get("/deal-rooms/{deal_room_id}/summary", response_model=DealSummary)
def get_deal_summary(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DealSummary:
    """The deal's diligence status in one call: key figures, bridge headline, flags,
    questions and review progress."""

    return deal_summary(_context(deal_room_id, current_user, session, settings))


# ---------------------------------------------------------------------------
# EBITDA bridge
# ---------------------------------------------------------------------------


class DecisionRequest(BaseModel):
    period_label: str
    action: str = Field(description="accept | adjust | reject | add | recategorize")
    item_key: str | None = None
    # Single currency units (not the document's scale).
    amount: float | None = None
    label: str | None = None
    category: str | None = None
    note: str | None = None


@router.get("/deal-rooms/{deal_room_id}/ebitda-bridge", response_model=DealBridge)
def get_bridge(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DealBridge:
    """Reported EBITDA, management's adjustments with their sources and possible support,
    the analyst's decisions, and both adjusted figures, per period."""

    return _context(deal_room_id, current_user, session, settings).bridge


@router.post(
    "/deal-rooms/{deal_room_id}/ebitda-bridge/decisions",
    response_model=DealBridge,
    status_code=status.HTTP_201_CREATED,
)
def decide_adjustment(
    deal_room_id: str,
    payload: DecisionRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DealBridge:
    """Accept, adjust (amount and note), reject (note) or recategorize an adjustment, or add
    the analyst's own (label, amount, note). Decisions are appended, never overwritten."""

    context = _context(deal_room_id, current_user, session, settings)
    try:
        decide(
            session,
            context.deal,
            context.bridge,
            current_user,
            period_label=payload.period_label,
            action=payload.action,
            item_key=payload.item_key,
            amount=payload.amount,
            label=payload.label,
            category=payload.category,
            note=payload.note,
        )
    except DecisionError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    session.commit()
    return load_context(session, settings, context.deal, current_user).bridge


# ---------------------------------------------------------------------------
# Red flags
# ---------------------------------------------------------------------------


class FlagReviewRequest(BaseModel):
    status: str = Field(description="confirmed | dismissed | open")
    note: str | None = None


@router.get("/deal-rooms/{deal_room_id}/red-flags", response_model=list[RedFlag])
def get_red_flags(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[RedFlag]:
    """Every rule that fires for the deal now, most severe first; dismissed flags last."""

    return evaluate(_context(deal_room_id, current_user, session, settings))


@router.post("/deal-rooms/{deal_room_id}/red-flags/{signature}/review", response_model=RedFlag)
def review_red_flag(
    deal_room_id: str,
    signature: str,
    payload: FlagReviewRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> RedFlag:
    context = _context(deal_room_id, current_user, session, settings)
    flag = next((f for f in evaluate(context) if f.signature == signature), None)
    if flag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such flag fires for this deal any more.")
    try:
        review_flag(session, context.deal, flag, current_user, payload.status, payload.note)
    except FlagReviewError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    session.commit()
    updated = next(
        f
        for f in evaluate(load_context(session, settings, context.deal, current_user))
        if f.signature == signature
    )
    return updated


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------


class QuestionSchema(BaseModel):
    id: str
    source_kind: str
    source_ref: dict[str, Any]
    topic: str
    priority: str
    text: str
    generated_text: str | None
    edited: bool
    evidence: list[dict[str, Any]]
    status: str
    answer: str | None
    answered_at: datetime | None
    # The evidence it was generated from has gone (resolved, dismissed, rejected).
    stale: bool
    created_at: datetime
    updated_at: datetime


class GenerateResult(BaseModel):
    created: int
    questions: list[QuestionSchema]


class QuestionCreate(BaseModel):
    text: str
    topic: str = "other"
    priority: str = "medium"


class QuestionUpdate(BaseModel):
    text: str | None = None
    topic: str | None = None
    priority: str | None = None
    status: str | None = None
    answer: str | None = None


def _question(q: ManagementQuestionModel, live: set[str] | None) -> QuestionSchema:
    return QuestionSchema(
        id=q.id,
        source_kind=q.source_kind,
        source_ref=q.source_ref,
        topic=q.topic,
        priority=q.priority,
        text=q.text,
        generated_text=q.generated_text,
        edited=bool(q.generated_text and q.text != q.generated_text),
        evidence=q.evidence,
        status=q.status,
        answer=q.answer,
        answered_at=q.answered_at,
        stale=bool(live is not None and q.signature and q.signature not in live),
        created_at=q.created_at,
        updated_at=q.updated_at,
    )


def _live_signatures(context: DealContext) -> set[str]:
    return {c.signature for c in question_service.candidates(context)}


@router.get("/deal-rooms/{deal_room_id}/questions", response_model=list[QuestionSchema])
def list_questions(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[QuestionSchema]:
    context = _context(deal_room_id, current_user, session, settings)
    live = _live_signatures(context)
    return [_question(q, live) for q in question_service.questions_for(session, context.deal.id)]


@router.post("/deal-rooms/{deal_room_id}/questions/generate", response_model=GenerateResult)
def generate_questions(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> GenerateResult:
    """Write questions for evidence that has none yet. Existing questions are never changed."""

    context = _context(deal_room_id, current_user, session, settings)
    created, live = question_service.generate(context)
    session.commit()
    return GenerateResult(
        created=created,
        questions=[
            _question(q, live) for q in question_service.questions_for(session, context.deal.id)
        ],
    )


@router.post(
    "/deal-rooms/{deal_room_id}/questions",
    response_model=QuestionSchema,
    status_code=status.HTTP_201_CREATED,
)
def create_question(
    deal_room_id: str,
    payload: QuestionCreate,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> QuestionSchema:
    context = _context(deal_room_id, current_user, session, settings)
    try:
        question = question_service.create_manual(
            session, context, text=payload.text, topic=payload.topic, priority=payload.priority
        )
    except question_service.QuestionError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    session.commit()
    return _question(question, None)


@router.patch("/questions/{question_id}", response_model=QuestionSchema)
def update_question(
    question_id: str,
    payload: QuestionUpdate,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> QuestionSchema:
    question = session.get(ManagementQuestionModel, question_id)
    if (
        question is None
        or DealRoomRepository(session).get(question.deal_room_id, current_user) is None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No question found with id {question_id}")
    try:
        question_service.update(
            session, question, current_user, **payload.model_dump(exclude_unset=True)
        )
    except question_service.QuestionError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    session.commit()
    return _question(question, None)


# ---------------------------------------------------------------------------
# Exports and metrics
# ---------------------------------------------------------------------------


def _download(content: bytes, media_type: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/deal-rooms/{deal_room_id}/exports/workbook",
    response_class=Response,
    summary="Download the diligence workbook (.xlsx)",
)
def export_workbook(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> Response:
    context = _context(deal_room_id, current_user, session, settings)
    content = build_workbook(
        context, evaluate(context), question_service.questions_for(session, context.deal.id)
    )
    stem = safe_filename(f"{context.deal.name}_diligence_workbook")
    return _download(content, XLSX_MEDIA_TYPE, f"{stem}.xlsx")


@router.get(
    "/deal-rooms/{deal_room_id}/exports/screening-report",
    response_class=Response,
    summary="Download the screening report as a PDF or Word file",
)
def export_screening_report(
    deal_room_id: str,
    format: Literal["pdf", "docx"] = "pdf",  # noqa: A002 - the query parameter is "format"
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> Response:
    context = _context(deal_room_id, current_user, session, settings)
    document = build_screening_report(
        context, evaluate(context), question_service.questions_for(session, context.deal.id)
    )
    content, media_type, extension = render(document, format)
    stem = safe_filename(f"{context.deal.name}_screening_report")
    return _download(content, media_type, f"{stem}.{extension}")


@router.get(
    "/deal-rooms/{deal_room_id}/exports/questions",
    response_class=Response,
    summary="Download the open questions for management as a Word or PDF file",
)
def export_questions(
    deal_room_id: str,
    format: Literal["pdf", "docx"] = "docx",  # noqa: A002 - the query parameter is "format"
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> Response:
    context = _context(deal_room_id, current_user, session, settings)
    document = build_questions_document(
        context, question_service.questions_for(session, context.deal.id)
    )
    content, media_type, extension = render(document, format)
    stem = safe_filename(f"{context.deal.name}_management_questions")
    return _download(content, media_type, f"{stem}.{extension}")


@router.get("/deal-rooms/{deal_room_id}/review-metrics", response_model=ReviewMetrics)
def review_metrics(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> ReviewMetrics:
    """Counts of what the deal team did with the system's output: review coverage, error
    rates by extraction method, decisions, dismissals, question edits and elapsed time."""

    context = _context(deal_room_id, current_user, session, settings)
    return compute_metrics(
        context, evaluate(context), question_service.questions_for(session, context.deal.id)
    )


__all__ = ["router"]
