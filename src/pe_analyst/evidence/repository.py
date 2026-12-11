"""Facts and their reviews: storing them, and reading each fact's current state.

A fact row never changes. Its *current* state comes from its latest review:

* no review     -> ``pending``; value as extracted; classification as extracted.
* ``accept``    -> ``accepted``; classification ``analyst_confirmed``.
* ``correct``   -> ``corrected``; the analyst's value (in the fact's own scale) replaces the
  extracted one for every consumer, and the extracted value stays visible beside it.
* ``reject``    -> ``rejected``; no consumer uses it.

Access follows the document: whoever may read a document may read and review its facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import DocumentModel, FactReviewModel, FinancialFactModel
from pe_analyst.document_intelligence.repository import DocumentRepository

from .builder import SCALE_FACTOR, FactDraft
from .metrics import EXPENSE_METRICS

REVIEW_ACTIONS = ("accept", "correct", "reject")
STATUS_FOR_ACTION = {"accept": "accepted", "correct": "corrected", "reject": "rejected"}


class ReviewError(ValueError):
    """The review request is incomplete (a correction without a value, no reason, ...)."""


@dataclass(slots=True)
class FactView:
    fact: FinancialFactModel
    document: DocumentModel
    status: str
    # The value every consumer should use, in single currency units; None when rejected or
    # when the unit is unknown.
    current_value: float | None
    # As written in the document's own scale, after any correction.
    current_reported_value: float
    classification: str
    latest_review: FactReviewModel | None


def normalized(metric: str, reported: float, scale: str | None) -> float | None:
    if scale is None:
        return None
    magnitude = abs(reported) if metric in EXPENSE_METRICS else reported
    return magnitude * SCALE_FACTOR[scale]


def view(
    fact: FinancialFactModel, document: DocumentModel, review: FactReviewModel | None
) -> FactView:
    if review is None:
        return FactView(
            fact, document, "pending", fact.value, fact.reported_value, fact.classification, None
        )
    status = STATUS_FOR_ACTION[review.action]
    if review.action == "reject":
        return FactView(
            fact, document, status, None, fact.reported_value, fact.classification, review
        )
    reported = (
        review.corrected_value
        if review.action == "correct" and review.corrected_value is not None
        else fact.reported_value
    )
    return FactView(
        fact,
        document,
        status,
        normalized(fact.metric, reported, fact.scale),
        reported,
        "analyst_confirmed",
        review,
    )


class FactRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def save(
        self, document: DocumentModel, drafts: list[FactDraft], processor_version: str | None
    ) -> int:
        """Store a document's facts. Called once per document version, after processing."""

        for draft in drafts:
            self.session.add(
                FinancialFactModel(
                    id=draft.id,
                    organization_id=document.organization_id,
                    document_id=document.id,
                    metric=draft.metric,
                    raw_label=draft.raw_label[:512],
                    reported_value=draft.reported_value,
                    raw_text=draft.raw_text[:128],
                    scale=draft.scale,
                    value=draft.value,
                    currency=draft.currency,
                    period_label=draft.period_label,
                    period_type=draft.period_type,
                    fiscal_year=draft.fiscal_year,
                    basis=draft.basis,
                    basis_source=draft.basis_source,
                    locator=draft.locator,
                    table_id=draft.table_id,
                    method=draft.method,
                    processor_version=processor_version,
                    classification=draft.classification,
                    derived_from=draft.derived_from,
                    formula=draft.formula,
                    confidence=draft.confidence,
                )
            )
        return len(drafts)

    def has_facts(self, document_id: str) -> bool:
        return (
            self.session.execute(
                select(FinancialFactModel.id)
                .where(FinancialFactModel.document_id == document_id)
                .limit(1)
            ).first()
            is not None
        )

    def review(
        self,
        fact: FinancialFactModel,
        document: DocumentModel,
        reviewer: UserPublic,
        action: str,
        *,
        corrected_value: float | None = None,
        reason: str | None = None,
    ) -> FactReviewModel:
        if action not in REVIEW_ACTIONS:
            raise ReviewError(f"Action must be one of: {', '.join(REVIEW_ACTIONS)}.")
        reason = (reason or "").strip() or None
        if action in ("correct", "reject") and reason is None:
            raise ReviewError("Say why: a correction or rejection needs a reason.")
        if action == "correct" and corrected_value is None:
            raise ReviewError("A correction needs the corrected value.")
        if action != "correct":
            corrected_value = None
        review = FactReviewModel(
            fact_id=fact.id,
            organization_id=fact.organization_id,
            reviewer_id=reviewer.id,
            action=action,
            corrected_value=corrected_value,
            reason=reason,
        )
        self.session.add(review)
        details: dict[str, Any] = {"metric": fact.metric, "period": fact.period_label}
        if corrected_value is not None:
            details.update({"from": fact.reported_value, "to": corrected_value})
        ActivityRepository(self.session).record(
            reviewer,
            f"fact.{STATUS_FOR_ACTION[action]}",
            "fact",
            fact.id,
            deal_room_id=document.deal_room_id,
            details=details,
        )
        self.session.flush()
        return review

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def _latest_reviews(self, fact_ids: list[str]) -> dict[str, FactReviewModel]:
        if not fact_ids:
            return {}
        latest: dict[str, FactReviewModel] = {}
        rows = self.session.execute(
            select(FactReviewModel)
            .where(FactReviewModel.fact_id.in_(fact_ids))
            .order_by(FactReviewModel.id)
        ).scalars()
        for review in rows:
            latest[review.fact_id] = review
        return latest

    def views(self, documents: list[DocumentModel]) -> list[FactView]:
        if not documents:
            return []
        by_id = {document.id: document for document in documents}
        facts = list(
            self.session.execute(
                select(FinancialFactModel)
                .where(FinancialFactModel.document_id.in_(list(by_id)))
                .order_by(FinancialFactModel.metric, FinancialFactModel.period_label)
            ).scalars()
        )
        reviews = self._latest_reviews([fact.id for fact in facts])
        return [view(fact, by_id[fact.document_id], reviews.get(fact.id)) for fact in facts]

    def for_deal(self, deal_room_id: str, user: UserPublic) -> list[FactView]:
        """Facts from every processed, latest-version document filed in the deal that the
        user can read."""

        documents = DocumentRepository(self.session).visible(
            user, deal_room_id=deal_room_id, latest_only=True
        )
        return self.views([d for d in documents if d.status == "processed"])

    def for_deal_unscoped(self, deal_room_id: str) -> list[FactView]:
        """Every fact in the deal, for reconciliation (which compares across the whole deal
        whoever triggered it; results are only ever shown to people with access)."""

        documents = list(
            self.session.execute(
                select(DocumentModel).where(
                    DocumentModel.deal_room_id == deal_room_id,
                    DocumentModel.status == "processed",
                )
            ).scalars()
        )
        newest: dict[str, DocumentModel] = {}
        for document in documents:
            current = newest.get(document.family_id)
            if current is None or document.version > current.version:
                newest[document.family_id] = document
        return self.views(list(newest.values()))

    def get(self, fact_id: str, user: UserPublic) -> FactView | None:
        fact = self.session.get(FinancialFactModel, fact_id)
        if fact is None:
            return None
        document = DocumentRepository(self.session).get(fact.document_id, user)
        if document is None:
            return None
        return view(fact, document, self._latest_reviews([fact.id]).get(fact.id))

    def history(self, fact_id: str) -> list[FactReviewModel]:
        return list(
            self.session.execute(
                select(FactReviewModel)
                .where(FactReviewModel.fact_id == fact_id)
                .order_by(FactReviewModel.id)
            ).scalars()
        )


__all__ = [
    "REVIEW_ACTIONS",
    "FactRepository",
    "FactView",
    "ReviewError",
    "normalized",
    "view",
]
