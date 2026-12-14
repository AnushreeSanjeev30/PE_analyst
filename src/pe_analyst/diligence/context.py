"""Everything a deal's diligence outputs are computed from, loaded once per request.

All of it is scoped to what the requesting user may read: facts and bridges come only from
documents they can see, so a flag or question never cites a document they cannot open.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings
from pe_analyst.db.models import (
    AdjustmentDecisionModel,
    DealRoomModel,
    DiscrepancyModel,
    DocumentModel,
)
from pe_analyst.document_intelligence.extraction import ExtractionStore, ProcessedDocument
from pe_analyst.document_intelligence.repository import DocumentRepository
from pe_analyst.evidence.bridge import (
    DealBridge,
    StoredBridge,
    compute,
    decisions_for,
    find_mentions,
    load_bridges,
)
from pe_analyst.evidence.reconciliation import ReconciliationResult, reconcile
from pe_analyst.evidence.repository import FactRepository, FactView


@dataclass(slots=True)
class DealContext:
    session: Session
    settings: Settings
    deal: DealRoomModel
    user: UserPublic
    documents: list[DocumentModel]
    views: list[FactView]
    bridges: list[StoredBridge]
    decisions: list[AdjustmentDecisionModel]
    discrepancies: list[DiscrepancyModel]
    _extractions: list[tuple[DocumentModel, ProcessedDocument]] | None = None
    _bridge: DealBridge | None = None
    _reconciliation: ReconciliationResult | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def extractions(self) -> list[tuple[DocumentModel, ProcessedDocument]]:
        """Each readable document's stored extraction (documents processed before Phase 2
        have none and are skipped)."""

        if self._extractions is None:
            loaded = []
            for document in self.documents:
                extraction = ExtractionStore.load(document.id, self.settings)
                if extraction is not None:
                    loaded.append((document, extraction))
            self._extractions = loaded
        return self._extractions

    @property
    def bridge(self) -> DealBridge:
        if self._bridge is None:
            adjustments = [a for stored in self.bridges for a in stored.adjustments]
            mentions = find_mentions(adjustments, self.extractions) if adjustments else {}
            visible = {view.fact.id for view in self.views}
            discrepancies = [
                d for d in self.discrepancies if d.fact_a_id in visible and d.fact_b_id in visible
            ]
            self._bridge = compute(
                self.views, self.bridges, self.decisions, discrepancies, mentions
            )
        return self._bridge

    @property
    def reconciliation(self) -> ReconciliationResult:
        if self._reconciliation is None:
            self._reconciliation = reconcile(self.views)
        return self._reconciliation

    def visible_discrepancies(self) -> list[DiscrepancyModel]:
        visible = {view.fact.id for view in self.views}
        return [d for d in self.discrepancies if d.fact_a_id in visible and d.fact_b_id in visible]


def load_context(
    session: Session, settings: Settings, deal: DealRoomModel, user: UserPublic
) -> DealContext:
    documents = [
        d
        for d in DocumentRepository(session).visible(user, deal_room_id=deal.id, latest_only=True)
        if d.status == "processed"
    ]
    views = FactRepository(session).views(documents)
    discrepancies = list(
        session.execute(
            select(DiscrepancyModel).where(DiscrepancyModel.deal_room_id == deal.id)
        ).scalars()
    )
    return DealContext(
        session=session,
        settings=settings,
        deal=deal,
        user=user,
        documents=documents,
        views=views,
        bridges=load_bridges(session, documents),
        decisions=decisions_for(session, deal.id),
        discrepancies=discrepancies,
    )


__all__ = ["DealContext", "load_context"]
