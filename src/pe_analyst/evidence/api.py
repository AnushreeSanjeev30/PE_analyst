"""Financial facts, the analyst review gate, and discrepancies.

* ``GET /documents/{id}/facts``, ``GET /deal-rooms/{id}/facts``: facts with their current state.
* ``GET /facts/{id}``: one fact with its full review history.
* ``POST /facts/{id}/reviews``: accept, correct or reject. Corrections and rejections need a
  reason; a correction is stored beside the original, never over it.
* ``GET /deal-rooms/{id}/discrepancies``, ``POST /deal-rooms/{id}/reconcile``.
* ``POST /discrepancies/{id}/resolve``: the analyst records which figure stands, or why both do.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.auth.dependencies import get_current_user
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import DiscrepancyModel, FactReviewModel, UserModel
from pe_analyst.db.session import get_db_session
from pe_analyst.deal_rooms.repository import DealRoomRepository
from pe_analyst.document_intelligence.repository import DocumentRepository
from pe_analyst.document_intelligence.schemas import display_name

from .metrics import label_for
from .reconciliation import RESOLUTIONS, reconcile, reconcile_deals, resolve
from .repository import FactRepository, FactView, ReviewError

router = APIRouter(tags=["evidence"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class FactSchema(BaseModel):
    id: str
    document_id: str
    document_name: str
    document_type: str | None
    metric: str
    metric_label: str
    raw_label: str
    period_label: str | None
    period_type: str | None
    fiscal_year: int | None
    basis: str | None
    basis_source: str | None
    # As extracted.
    reported_value: float
    raw_text: str
    scale: str | None
    value: float | None
    currency: str | None
    # After review: what every consumer uses.
    status: str
    current_value: float | None
    current_reported_value: float
    classification: str
    method: str
    confidence: float
    locator: dict[str, Any]
    derived_from: list[str] | None
    formula: str | None
    review_reason: str | None
    reviewed_at: datetime | None


class ReviewSchema(BaseModel):
    id: int
    reviewer_id: str
    reviewer_email: str | None
    action: str
    corrected_value: float | None
    reason: str | None
    created_at: datetime


class FactDetailSchema(FactSchema):
    history: list[ReviewSchema]


class ReviewRequest(BaseModel):
    action: str = Field(description="accept | correct | reject")
    # For "correct": the value as the document should be read, in the fact's own scale.
    corrected_value: float | None = None
    reason: str | None = None


class DiscrepancySchema(BaseModel):
    id: str
    metric: str
    metric_label: str
    period_label: str
    a: FactSchema
    b: FactSchema
    value_a: float
    value_b: float
    difference: float
    pct_difference: float | None
    reasons: list[dict[str, str]]
    status: str
    resolution: str | None
    resolution_note: str | None
    resolved_by: str | None
    resolved_at: datetime | None
    created_at: datetime


class ResolveRequest(BaseModel):
    resolution: str = Field(description="a_correct | b_correct | both_valid | neither")
    note: str


class ReconcileSummary(BaseModel):
    open: int
    resolved: int
    compared_groups: int
    gaps: dict[str, list[int]]
    not_comparable: list[str]


def _fact(item: FactView) -> FactSchema:
    fact, review = item.fact, item.latest_review
    return FactSchema(
        id=fact.id,
        document_id=fact.document_id,
        document_name=display_name(item.document.file_name),
        document_type=item.document.document_type,
        metric=fact.metric,
        metric_label=label_for(fact.metric),
        raw_label=fact.raw_label,
        period_label=fact.period_label,
        period_type=fact.period_type,
        fiscal_year=fact.fiscal_year,
        basis=fact.basis,
        basis_source=fact.basis_source,
        reported_value=fact.reported_value,
        raw_text=fact.raw_text,
        scale=fact.scale,
        value=fact.value,
        currency=fact.currency,
        status=item.status,
        current_value=item.current_value,
        current_reported_value=item.current_reported_value,
        classification=item.classification,
        method=fact.method,
        confidence=fact.confidence,
        locator=fact.locator,
        derived_from=fact.derived_from,
        formula=fact.formula,
        review_reason=review.reason if review else None,
        reviewed_at=review.created_at if review else None,
    )


def _deal_or_404(deal_room_id: str, user: UserPublic, session: Session) -> Any:
    deal = DealRoomRepository(session).get(deal_room_id, user)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No deal found with id {deal_room_id}")
    return deal


def _discrepancy(record: DiscrepancyModel, views: dict[str, FactView]) -> DiscrepancySchema | None:
    a, b = views.get(record.fact_a_id), views.get(record.fact_b_id)
    if a is None or b is None:
        return None  # a side the caller cannot read: show nothing rather than half a record
    return DiscrepancySchema(
        id=record.id,
        metric=record.metric,
        metric_label=label_for(record.metric),
        period_label=record.period_label,
        a=_fact(a),
        b=_fact(b),
        value_a=record.value_a,
        value_b=record.value_b,
        difference=record.difference,
        pct_difference=record.pct_difference,
        reasons=record.reasons,
        status=record.status,
        resolution=record.resolution,
        resolution_note=record.resolution_note,
        resolved_by=record.resolved_by,
        resolved_at=record.resolved_at,
        created_at=record.created_at,
    )


# ---------------------------------------------------------------------------
# Facts and reviews
# ---------------------------------------------------------------------------


@router.get("/documents/{document_id}/facts", response_model=list[FactSchema])
def document_facts(
    document_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[FactSchema]:
    document = DocumentRepository(session).get(document_id, current_user)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No document found with id {document_id}")
    return [_fact(item) for item in FactRepository(session).views([document])]


@router.get("/deal-rooms/{deal_room_id}/facts", response_model=list[FactSchema])
def deal_facts(
    deal_room_id: str,
    metric: str | None = None,
    fact_status: str | None = None,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[FactSchema]:
    """Every fact in the deal's documents; ``metric`` and ``fact_status`` (pending, accepted,
    corrected, rejected) narrow the list."""

    _deal_or_404(deal_room_id, current_user, session)
    items = FactRepository(session).for_deal(deal_room_id, current_user)
    return [
        _fact(item)
        for item in items
        if (metric is None or item.fact.metric == metric)
        and (fact_status is None or item.status == fact_status)
    ]


@router.get("/facts/{fact_id}", response_model=FactDetailSchema)
def get_fact(
    fact_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> FactDetailSchema:
    repository = FactRepository(session)
    item = repository.get(fact_id, current_user)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No fact found with id {fact_id}")
    return FactDetailSchema(
        **_fact(item).model_dump(), history=_history(session, repository.history(fact_id))
    )


def _history(session: Session, reviews: list[FactReviewModel]) -> list[ReviewSchema]:
    emails = {
        user.id: user.email
        for user in session.execute(
            select(UserModel).where(UserModel.id.in_({r.reviewer_id for r in reviews}))
        ).scalars()
    }
    return [
        ReviewSchema(
            id=review.id,
            reviewer_id=review.reviewer_id,
            reviewer_email=emails.get(review.reviewer_id),
            action=review.action,
            corrected_value=review.corrected_value,
            reason=review.reason,
            created_at=review.created_at,
        )
        for review in reviews
    ]


@router.post(
    "/facts/{fact_id}/reviews", response_model=FactDetailSchema, status_code=status.HTTP_201_CREATED
)
def review_fact(
    fact_id: str,
    payload: ReviewRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> FactDetailSchema:
    repository = FactRepository(session)
    item = repository.get(fact_id, current_user)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No fact found with id {fact_id}")
    try:
        repository.review(
            item.fact,
            item.document,
            current_user,
            payload.action,
            corrected_value=payload.corrected_value,
            reason=payload.reason,
        )
    except ReviewError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    reconcile_deals(session, {item.document.deal_room_id})
    session.commit()
    updated = repository.get(fact_id, current_user)
    assert updated is not None
    return FactDetailSchema(
        **_fact(updated).model_dump(), history=_history(session, repository.history(fact_id))
    )


# ---------------------------------------------------------------------------
# Discrepancies
# ---------------------------------------------------------------------------


@router.get("/deal-rooms/{deal_room_id}/discrepancies", response_model=list[DiscrepancySchema])
def deal_discrepancies(
    deal_room_id: str,
    discrepancy_status: str | None = None,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> list[DiscrepancySchema]:
    """Disagreements between the deal's documents; ``discrepancy_status`` (open, resolved,
    obsolete) narrows the list. Open ones come first."""

    _deal_or_404(deal_room_id, current_user, session)
    views = {
        item.fact.id: item for item in FactRepository(session).for_deal(deal_room_id, current_user)
    }
    statement = select(DiscrepancyModel).where(DiscrepancyModel.deal_room_id == deal_room_id)
    if discrepancy_status:
        statement = statement.where(DiscrepancyModel.status == discrepancy_status)
    order = {"open": 0, "resolved": 1, "obsolete": 2}
    records = sorted(
        session.execute(statement).scalars(),
        key=lambda r: (order.get(r.status, 3), r.metric, r.period_label),
    )
    return [schema for record in records if (schema := _discrepancy(record, views)) is not None]


@router.post("/deal-rooms/{deal_room_id}/reconcile", response_model=ReconcileSummary)
def reconcile_deal(
    deal_room_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> ReconcileSummary:
    """Compare the deal's documents again (this also happens automatically after uploads and
    reviews), and summarise what was compared, what disagrees and which periods are missing."""

    deal = _deal_or_404(deal_room_id, current_user, session)
    reconcile_deals(session, {deal.id})
    session.commit()
    result = reconcile(FactRepository(session).for_deal_unscoped(deal.id))
    counts = {"open": 0, "resolved": 0}
    for record in session.execute(
        select(DiscrepancyModel).where(DiscrepancyModel.deal_room_id == deal.id)
    ).scalars():
        if record.status in counts:
            counts[record.status] += 1
    return ReconcileSummary(
        open=counts["open"],
        resolved=counts["resolved"],
        compared_groups=result.compared_groups,
        gaps=result.gaps,
        not_comparable=result.not_comparable,
    )


@router.post("/discrepancies/{discrepancy_id}/resolve", response_model=DiscrepancySchema)
def resolve_discrepancy(
    discrepancy_id: str,
    payload: ResolveRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_current_user),  # noqa: B008
) -> DiscrepancySchema:
    record = session.get(DiscrepancyModel, discrepancy_id)
    if record is None or DealRoomRepository(session).get(record.deal_room_id, current_user) is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No discrepancy found with id {discrepancy_id}"
        )
    if record.status == "obsolete":
        raise HTTPException(status.HTTP_409_CONFLICT, "This disagreement no longer exists.")
    try:
        resolve(session, record, payload.resolution, payload.note, current_user.id)
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    session.commit()
    views = {
        item.fact.id: item
        for item in FactRepository(session).for_deal(record.deal_room_id, current_user)
    }
    schema = _discrepancy(record, views)
    if schema is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No discrepancy found with id {discrepancy_id}"
        )
    return schema


__all__ = ["RESOLUTIONS", "router"]
