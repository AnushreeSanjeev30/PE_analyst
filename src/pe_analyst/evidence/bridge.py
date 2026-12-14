"""The deal's EBITDA bridge: from reported EBITDA, through management's adjustments, to the
analyst's diligence-adjusted EBITDA (Phase 6, quality-of-earnings review).

Deterministic, and nothing is accepted on the analyst's behalf. For each period with a
management bridge:

* **Base.** The reported EBITDA every adjustment is added to: the figure an analyst chose
  when resolving an EBITDA discrepancy, else the most authoritative current EBITDA fact
  (audited accounts first; actuals before projections). Only when the deal has no EBITDA
  fact at all is management's own starting line used, and the response says so.
* **Items.** The same adjustment in several documents (matched by normalized label) is one
  item, showing each document's amount. The *primary* amount comes from the dedicated
  adjustment schedule if there is one, else from the most recently uploaded bridge. Items
  whose amounts differ between documents, or that some bridges leave out, are marked.
* **Footing.** Each management bridge is checked: does its start plus its adjustments equal
  its stated adjusted EBITDA?
* **Decisions.** Each item is pending until the analyst accepts it (at management's amount),
  adjusts it (to their own amount, with a note) or rejects it (with a note). Analysts can add
  adjustments management did not make. Diligence-adjusted EBITDA is the base plus accepted,
  adjusted and analyst items; pending items are totalled separately, never included.
* **Support.** Lines elsewhere in the data room that mention an adjustment (its key words,
  and ideally its amount) are listed as possible support, for the analyst to read.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import (
    AdjustmentDecisionModel,
    DealRoomModel,
    DiscrepancyModel,
    DocumentModel,
    EbitdaAdjustmentModel,
    EbitdaBridgeModel,
)
from pe_analyst.document_intelligence.extraction import ProcessedDocument
from pe_analyst.document_intelligence.schemas import display_name
from pe_analyst.document_intelligence.structure import parse_cell_number

from .adjustments import CATEGORY_LABELS, SCRUTINY, BridgeDraft, categorize
from .builder import SCALE_FACTOR
from .reconciliation import AUTHORITY, RELATIVE_TOLERANCE
from .repository import FactView

DECISION_ACTIONS = ("accept", "adjust", "reject", "add", "recategorize")
STATE_FOR_ACTION = {
    "accept": "accepted",
    "adjust": "adjusted",
    "reject": "rejected",
    "add": "added",
}
NON_ACTUAL = frozenset({"projected", "budget"})
SCHEDULE_TYPE = "management_adjustment_schedule"
ANALYST_PREFIX = "analyst:"


class DecisionError(ValueError):
    """The decision request is incomplete or names an item that does not exist."""


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def save_bridges(session: Session, document: DocumentModel, bridges: list[BridgeDraft]) -> int:
    count = 0
    for bridge in bridges:
        session.add(
            EbitdaBridgeModel(
                id=bridge.id,
                organization_id=document.organization_id,
                document_id=document.id,
                period_label=bridge.period_label,
                fiscal_year=bridge.fiscal_year,
                start_label=bridge.start_label[:512],
                start_value=bridge.start_value,
                end_label=bridge.end_label[:512],
                end_value=bridge.end_value,
                scale=bridge.scale,
                currency=bridge.currency,
                locator=bridge.locator,
                table_id=bridge.table_id,
                method=bridge.method,
                confidence=bridge.confidence,
            )
        )
        # The adjustments reference the bridge by foreign key but have no ORM relationship,
        # so the unit of work cannot order the inserts: write the bridge first.
        session.flush()
        for item in bridge.adjustments:
            session.add(
                EbitdaAdjustmentModel(
                    id=item.id,
                    organization_id=document.organization_id,
                    document_id=document.id,
                    bridge_id=bridge.id,
                    position=item.position,
                    label=item.label[:512],
                    item_key=item.item_key,
                    reported_amount=item.reported_amount,
                    raw_text=item.raw_text[:128],
                    scale=item.scale,
                    value=item.value,
                    currency=item.currency,
                    period_label=item.period_label,
                    fiscal_year=item.fiscal_year,
                    category=item.category,
                    locator=item.locator,
                    method=item.method,
                    confidence=item.confidence,
                )
            )
            count += 1
    return count


def has_bridges(session: Session, document_id: str) -> bool:
    return (
        session.execute(
            select(EbitdaBridgeModel.id)
            .where(EbitdaBridgeModel.document_id == document_id)
            .limit(1)
        ).first()
        is not None
    )


@dataclass(slots=True)
class StoredBridge:
    bridge: EbitdaBridgeModel
    document: DocumentModel
    adjustments: list[EbitdaAdjustmentModel]


def load_bridges(session: Session, documents: list[DocumentModel]) -> list[StoredBridge]:
    if not documents:
        return []
    by_id = {document.id: document for document in documents}
    bridges = list(
        session.execute(
            select(EbitdaBridgeModel).where(EbitdaBridgeModel.document_id.in_(list(by_id)))
        ).scalars()
    )
    adjustments: dict[str, list[EbitdaAdjustmentModel]] = defaultdict(list)
    if bridges:
        for item in session.execute(
            select(EbitdaAdjustmentModel)
            .where(EbitdaAdjustmentModel.bridge_id.in_([b.id for b in bridges]))
            .order_by(EbitdaAdjustmentModel.position)
        ).scalars():
            adjustments[item.bridge_id].append(item)
    return [StoredBridge(b, by_id[b.document_id], adjustments[b.id]) for b in bridges]


def decisions_for(session: Session, deal_room_id: str) -> list[AdjustmentDecisionModel]:
    return list(
        session.execute(
            select(AdjustmentDecisionModel)
            .where(AdjustmentDecisionModel.deal_room_id == deal_room_id)
            .order_by(AdjustmentDecisionModel.id)
        ).scalars()
    )


# ---------------------------------------------------------------------------
# Response shapes
# ---------------------------------------------------------------------------


class SourceRef(BaseModel):
    document_id: str
    document_name: str
    document_type: str | None
    locator: dict[str, Any]


class Mention(SourceRef):
    excerpt: str
    # True when the line also states the adjustment's amount.
    amount_match: bool


class ItemSource(SourceRef):
    adjustment_id: str
    label: str
    reported_amount: float
    raw_text: str
    scale: str | None
    value: float | None
    confidence: float


class DecisionRecord(BaseModel):
    id: int
    action: str
    amount: float | None
    label: str | None
    category: str | None
    note: str | None
    decided_by: str
    created_at: datetime


class BridgeItem(BaseModel):
    key: str
    label: str
    category: str
    category_label: str
    category_source: str  # rules | analyst
    scrutiny: str
    origin: str  # management | analyst
    sources: list[ItemSource]
    # In single currency units; None when the unit is unknown.
    management_amount: float | None
    consistent: bool
    missing_from: list[str]
    state: str  # pending | accepted | adjusted | rejected | added
    diligence_amount: float | None
    note: str | None
    history: list[DecisionRecord]
    mentions: list[Mention]


class SourceBridge(SourceRef):
    bridge_id: str
    primary: bool
    start_label: str
    start_value: float | None
    end_label: str
    end_value: float | None
    adjustments_total: float | None
    scale: str | None
    foots: bool
    footing_difference: float | None  # as written, in the document's scale


class BaseFigure(BaseModel):
    value: float
    reason: str
    source: SourceRef | None
    fact_id: str | None


class PeriodBridge(BaseModel):
    period_label: str
    scale: str | None
    currency: str | None
    base: BaseFigure | None
    sources: list[SourceBridge]
    items: list[BridgeItem]
    management_adjusted: float | None
    management_adjustments_total: float | None
    diligence_adjustments_total: float
    diligence_adjusted: float | None
    pending_total: float
    pending_count: int
    decided_count: int
    revenue: float | None
    base_margin: float | None
    management_margin: float | None
    diligence_margin: float | None
    adjustments_pct_of_base: float | None
    notes: list[str]


class DealBridge(BaseModel):
    periods: list[PeriodBridge]
    categories: dict[str, str]


# ---------------------------------------------------------------------------
# Computation
# ---------------------------------------------------------------------------


def _authority(document: DocumentModel) -> int:
    kind = document.document_type or "other"
    return AUTHORITY.index(kind) if kind in AUTHORITY else len(AUTHORITY)


def _ref(document: DocumentModel, locator: dict[str, Any]) -> dict[str, Any]:
    return {
        "document_id": document.id,
        "document_name": display_name(document.file_name),
        "document_type": document.document_type,
        "locator": locator,
    }


def _agree(a: float, b: float, scale: str | None) -> bool:
    unit = SCALE_FACTOR[scale or "ones"]
    return abs(a - b) <= max(RELATIVE_TOLERANCE * max(abs(a), abs(b)), 0.5 * unit)


def authoritative(
    views: list[FactView], metric: str, period: str, discrepancies: list[DiscrepancyModel]
) -> tuple[FactView, str] | None:
    candidates = [
        v
        for v in views
        if v.fact.metric == metric
        and v.fact.period_label == period
        and v.status != "rejected"
        and v.current_value is not None
    ]
    if not candidates:
        return None
    by_id = {v.fact.id: v for v in candidates}
    for record in discrepancies:
        if (
            record.metric == metric
            and record.period_label == period
            and record.status == "resolved"
            and record.resolution in ("a_correct", "b_correct")
        ):
            chosen = record.fact_a_id if record.resolution == "a_correct" else record.fact_b_id
            if chosen in by_id:
                return by_id[
                    chosen
                ], "The analyst resolved the discrepancy in favour of this figure."
    actuals = [v for v in candidates if v.fact.basis not in NON_ACTUAL] or candidates
    best = min(
        actuals,
        key=lambda v: (
            _authority(v.document),
            v.fact.classification == "calculated",
            -v.fact.confidence,
        ),
    )
    kind = (best.document.document_type or "other").replace("_", " ")
    how = " (calculated: " + best.fact.formula + ")" if best.fact.formula else ""
    reviewed = " Confirmed by an analyst." if best.status in ("accepted", "corrected") else ""
    return best, f"The most authoritative figure in the deal: {kind}{how}.{reviewed}"


def _value(adjustment: EbitdaAdjustmentModel) -> float | None:
    return adjustment.value


def compute(
    views: list[FactView],
    bridges: list[StoredBridge],
    decisions: list[AdjustmentDecisionModel],
    discrepancies: list[DiscrepancyModel],
    mentions: dict[str, list[Mention]] | None = None,
) -> DealBridge:
    mentions = mentions or {}
    by_period: dict[str, list[StoredBridge]] = defaultdict(list)
    for stored in bridges:
        by_period[stored.bridge.period_label].append(stored)
    decided: dict[tuple[str, str], list[AdjustmentDecisionModel]] = defaultdict(list)
    for decision in decisions:
        decided[(decision.period_label, decision.item_key)].append(decision)
    periods = sorted(set(by_period) | {p for p, k in decided if k.startswith(ANALYST_PREFIX)})
    return DealBridge(
        periods=[
            _period(period, by_period.get(period, []), decided, views, discrepancies, mentions)
            for period in periods
        ],
        categories=CATEGORY_LABELS,
    )


def _primary(sources: list[StoredBridge]) -> StoredBridge | None:
    if not sources:
        return None
    return min(
        sources,
        key=lambda s: (
            s.document.document_type != SCHEDULE_TYPE,
            -(s.document.created_at.timestamp() if s.document.created_at else 0),
            s.document.id,
        ),
    )


def _history(records: list[AdjustmentDecisionModel]) -> list[DecisionRecord]:
    return [
        DecisionRecord(
            id=r.id,
            action=r.action,
            amount=r.amount,
            label=r.label,
            category=r.category,
            note=r.note,
            decided_by=r.decided_by,
            created_at=r.created_at,
        )
        for r in records
    ]


def _period(
    period: str,
    sources: list[StoredBridge],
    decided: dict[tuple[str, str], list[AdjustmentDecisionModel]],
    views: list[FactView],
    discrepancies: list[DiscrepancyModel],
    mentions: dict[str, list[Mention]],
) -> PeriodBridge:
    notes: list[str] = []
    primary = _primary(sources)
    scale = primary.bridge.scale if primary else None
    currency = primary.bridge.currency if primary else None

    # Base
    base: BaseFigure | None = None
    chosen = authoritative(views, "ebitda", period, discrepancies)
    if chosen is not None:
        view, reason = chosen
        assert view.current_value is not None
        base = BaseFigure(
            value=view.current_value,
            reason=reason,
            source=SourceRef(**_ref(view.document, view.fact.locator)),
            fact_id=view.fact.id,
        )
    elif primary is not None and primary.bridge.scale:
        base = BaseFigure(
            value=primary.bridge.start_value * SCALE_FACTOR[primary.bridge.scale],
            reason="No reported EBITDA elsewhere in the deal: management's starting figure is "
            "used. Upload the accounts to test it.",
            source=SourceRef(**_ref(primary.document, primary.bridge.locator)),
            fact_id=None,
        )
    else:
        notes.append("No reported EBITDA with a known unit: the bridge cannot be totalled.")

    # Source bridges and their footing
    source_rows: list[SourceBridge] = []
    for stored in sorted(sources, key=lambda s: (s is not primary, _authority(s.document))):
        b = stored.bridge
        written = sum(a.reported_amount for a in stored.adjustments)
        difference = b.start_value + written - b.end_value
        tolerance = max(RELATIVE_TOLERANCE * abs(b.end_value), 0.5)
        unit = SCALE_FACTOR[b.scale] if b.scale else None
        source_rows.append(
            SourceBridge(
                **_ref(stored.document, b.locator),
                bridge_id=b.id,
                primary=stored is primary,
                start_label=b.start_label,
                start_value=b.start_value * unit if unit else None,
                end_label=b.end_label,
                end_value=b.end_value * unit if unit else None,
                adjustments_total=written * unit if unit else None,
                scale=b.scale,
                foots=abs(difference) <= tolerance,
                footing_difference=round(difference, 6),
            )
        )

    # Items
    grouped: dict[str, list[tuple[StoredBridge, EbitdaAdjustmentModel]]] = defaultdict(list)
    order: dict[str, tuple[int, int]] = {}
    for stored in sources:
        for adjustment in stored.adjustments:
            grouped[adjustment.item_key].append((stored, adjustment))
            rank = (0 if stored is primary else 1, adjustment.position)
            order[adjustment.item_key] = min(order.get(adjustment.item_key, rank), rank)
    items: list[BridgeItem] = []
    for key in sorted(grouped, key=lambda k: order[k]):
        entries = grouped[key]
        _, lead = next(
            ((s, a) for s, a in entries if s is primary),
            min(entries, key=lambda e: _authority(e[0].document)),
        )
        values = [a.value for _, a in entries]
        known = [v for v in values if v is not None]
        consistent = all(_agree(known[0], v, lead.scale) for v in known[1:]) if known else True
        present = {s.bridge.id for s, _ in entries}
        missing = [
            display_name(s.document.file_name) for s in sources if s.bridge.id not in present
        ]
        records = decided.get((period, key), [])
        items.append(
            _item(
                key,
                lead.label,
                lead.category,
                "management",
                [
                    ItemSource(
                        **_ref(s.document, a.locator),
                        adjustment_id=a.id,
                        label=a.label,
                        reported_amount=a.reported_amount,
                        raw_text=a.raw_text,
                        scale=a.scale,
                        value=a.value,
                        confidence=a.confidence,
                    )
                    for s, a in sorted(entries, key=lambda e: e[0] is not primary)
                ],
                _value(lead),
                consistent,
                missing,
                records,
                [m for _, a in entries for m in mentions.get(a.id, [])],
            )
        )
    # Analyst adjustments
    for (decision_period, key), records in decided.items():
        if decision_period != period or not key.startswith(ANALYST_PREFIX):
            continue
        added = next((r for r in records if r.action == "add"), None)
        if added is None:
            continue
        item = _item(
            key,
            added.label or "Analyst adjustment",
            added.category or categorize(added.label or ""),
            "analyst",
            [],
            None,
            True,
            [],
            records,
            [],
        )
        if item.state != "rejected":
            items.append(item)

    # Totals
    management_total = None
    if all(i.management_amount is not None for i in items if i.origin == "management"):
        management_total = sum(
            i.management_amount or 0.0 for i in items if i.origin == "management"
        )
    diligence_total = sum(
        i.diligence_amount or 0.0 for i in items if i.diligence_amount is not None
    )
    pending = [i for i in items if i.state == "pending"]
    pending_total = sum(i.management_amount or 0.0 for i in pending)
    if any(i.management_amount is None for i in items if i.origin == "management"):
        notes.append(
            "Some adjustments state no unit, so they are not totalled. Check the bridge's unit."
        )
    management_adjusted = None
    if primary is not None and primary.bridge.scale:
        management_adjusted = primary.bridge.end_value * SCALE_FACTOR[primary.bridge.scale]
    diligence_adjusted = base.value + diligence_total if base else None

    revenue_pick = authoritative(views, "revenue", period, discrepancies)
    revenue = revenue_pick[0].current_value if revenue_pick else None

    def margin(value: float | None) -> float | None:
        return value / revenue if value is not None and revenue else None

    for row in source_rows:
        if not row.foots:
            notes.append(
                f"{row.document_name}: the bridge does not add up ({row.start_label} plus the "
                f"adjustments differs from {row.end_label} by {row.footing_difference:g})."
            )
    return PeriodBridge(
        period_label=period,
        scale=scale,
        currency=currency,
        base=base,
        sources=source_rows,
        items=items,
        management_adjusted=management_adjusted,
        management_adjustments_total=management_total,
        diligence_adjustments_total=diligence_total,
        diligence_adjusted=diligence_adjusted,
        pending_total=pending_total,
        pending_count=len(pending),
        decided_count=sum(1 for i in items if i.state != "pending"),
        revenue=revenue,
        base_margin=margin(base.value if base else None),
        management_margin=margin(management_adjusted),
        diligence_margin=margin(diligence_adjusted),
        adjustments_pct_of_base=(
            management_total / base.value
            if management_total is not None and base and base.value
            else None
        ),
        notes=notes,
    )


def _item(
    key: str,
    label: str,
    rule_category: str,
    origin: str,
    sources: list[ItemSource],
    management_amount: float | None,
    consistent: bool,
    missing: list[str],
    records: list[AdjustmentDecisionModel],
    found: list[Mention],
) -> BridgeItem:
    category, category_source = rule_category, "rules" if origin == "management" else "analyst"
    for record in records:
        if record.category:
            category, category_source = record.category, "analyst"
    state, amount, note = "pending", None, None
    for record in records:
        if record.action == "recategorize":
            continue
        note = record.note
        if record.action == "accept":
            state, amount = "accepted", management_amount
        elif record.action == "reject":
            state, amount = "rejected", 0.0
        elif record.action in ("adjust", "add"):
            state = "adjusted" if origin == "management" else "added"
            amount = record.amount
    unique: dict[tuple[str, str], Mention] = {}
    for mention in sorted(found, key=lambda m: not m.amount_match):
        unique.setdefault((mention.document_id, mention.excerpt), mention)
    return BridgeItem(
        key=key,
        label=label,
        category=category,
        category_label=CATEGORY_LABELS.get(category, category),
        category_source=category_source,
        scrutiny=SCRUTINY.get(category, "medium"),
        origin=origin,
        sources=sources,
        management_amount=management_amount,
        consistent=consistent,
        missing_from=missing,
        state=state,
        diligence_amount=amount,
        note=note,
        history=_history(records),
        mentions=list(unique.values())[:4],
    )


# ---------------------------------------------------------------------------
# Possible support elsewhere in the data room
# ---------------------------------------------------------------------------

_STOP = frozenset(
    "of the and for to a an in on at by with from costs cost expense expenses adjustment "
    "adjustments normalisation normalization normalised normalized one off non recurring add "
    "back addback item items other fy reversal impact effect".split()
)
_NUMBER_TOKEN = re.compile(r"\(?-?[$€£]?\d[\d,]*(?:\.\d+)?\)?")


def keywords(label: str) -> list[str]:
    words = re.findall(r"[a-z]+", label.lower())
    return sorted({w for w in words if w not in _STOP and len(w) > 2})


def find_mentions(
    adjustments: list[EbitdaAdjustmentModel],
    extractions: list[tuple[DocumentModel, ProcessedDocument]],
) -> dict[str, list[Mention]]:
    """Lines in the deal's documents that mention each adjustment: at least two of its key
    words (or its only one). Pages and sheets holding a bridge are skipped: another bridge
    repeating an adjustment is not support for it."""

    found: dict[str, list[Mention]] = defaultdict(list)
    lines: list[tuple[DocumentModel, dict[str, Any], str, set[str], set[float]]] = []
    for document, extraction in extractions:
        for block in extraction.text_blocks:
            for line in block.text.splitlines():
                text = line.strip()
                if len(text) < 12:
                    continue
                words = set(re.findall(r"[a-z]+", text.lower()))
                numbers = {
                    abs(n)
                    for token in _NUMBER_TOKEN.findall(text)
                    if (n := parse_cell_number(token)) is not None
                }
                lines.append((document, block.locator.model_dump(), text, words, numbers))
    bridge_places = {
        (a.document_id, a.locator.get("page"), a.locator.get("sheet"), a.locator.get("slide"))
        for a in adjustments
    }
    for adjustment in adjustments:
        terms = keywords(adjustment.label)
        if not terms:
            continue
        needed = min(2, len(terms))
        for document, locator, text, words, numbers in lines:
            place = (document.id, locator.get("page"), locator.get("sheet"), locator.get("slide"))
            if place in bridge_places:
                continue
            if sum(term in words for term in terms) < needed:
                continue
            found[adjustment.id].append(
                Mention(
                    **_ref(document, locator),
                    excerpt=text[:240],
                    amount_match=abs(adjustment.reported_amount) in numbers,
                )
            )
    return found


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------


def decide(
    session: Session,
    deal: DealRoomModel,
    bridge: DealBridge,
    user: UserPublic,
    *,
    period_label: str,
    action: str,
    item_key: str | None = None,
    amount: float | None = None,
    label: str | None = None,
    category: str | None = None,
    note: str | None = None,
) -> AdjustmentDecisionModel:
    if action not in DECISION_ACTIONS:
        raise DecisionError(f"Action must be one of: {', '.join(DECISION_ACTIONS)}.")
    note = (note or "").strip() or None
    label = (label or "").strip() or None
    if category is not None and category not in CATEGORY_LABELS:
        raise DecisionError(f"Category must be one of: {', '.join(CATEGORY_LABELS)}.")
    period = next((p for p in bridge.periods if p.period_label == period_label), None)
    if action == "add":
        if label is None or amount is None or note is None:
            raise DecisionError("An analyst adjustment needs a label, an amount and a note.")
        if period is None or not period_label.strip():
            raise DecisionError("Analyst adjustments are added to a period with a bridge.")
        item_key = f"{ANALYST_PREFIX}{uuid4()}"
        category = category or categorize(label)
    else:
        item = next((i for i in period.items if i.key == item_key), None) if period else None
        if item is None:
            raise DecisionError("No such adjustment for that period.")
        if action == "adjust" and (amount is None or note is None):
            raise DecisionError("An adjusted amount needs the amount and a note saying why.")
        if action == "reject" and note is None:
            raise DecisionError("Say why: a rejection needs a note.")
        if action == "recategorize" and category is None:
            raise DecisionError("Choose the category.")
        if action == "accept" and item.origin == "management" and item.management_amount is None:
            raise DecisionError(
                "This adjustment states no unit; adjust it to an amount instead of accepting it."
            )
        if action in ("accept", "reject", "recategorize"):
            amount = None
        if action == "accept" and item.origin == "analyst":
            raise DecisionError("Analyst adjustments are adjusted or removed, not accepted.")
    assert item_key is not None
    record = AdjustmentDecisionModel(
        organization_id=deal.organization_id,
        deal_room_id=deal.id,
        period_label=period_label,
        item_key=item_key,
        action=action,
        amount=amount,
        label=label if action == "add" else None,
        category=category,
        note=note,
        decided_by=user.id,
    )
    session.add(record)
    session.flush()
    ActivityRepository(session).record(
        user,
        f"adjustment.{STATE_FOR_ACTION.get(action, action)}",
        "adjustment",
        item_key[:64],
        deal_room_id=deal.id,
        details={"period": period_label, "item": label or item_key, "amount": amount},
    )
    return record


__all__ = [
    "DECISION_ACTIONS",
    "BridgeItem",
    "DealBridge",
    "DecisionError",
    "Mention",
    "PeriodBridge",
    "SourceRef",
    "authoritative",
    "compute",
    "decide",
    "decisions_for",
    "find_mentions",
    "has_bridges",
    "keywords",
    "load_bridges",
    "save_bridges",
]
