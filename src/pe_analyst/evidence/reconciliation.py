"""Cross-document reconciliation: where documents in a deal disagree, and why they might.

Deterministic. For each metric and period in a deal:

1. Take the current facts (after reviews; rejected ones and those without a known unit are
   left out), one per document. A reported figure is preferred to a calculated one.
2. Group documents whose values agree: within ``RELATIVE_TOLERANCE``, or within half a unit
   of the coarser stated scale (1,000 $m and 1,000,000 $k agree).
3. Every pair of disagreeing groups is one discrepancy, each side represented by its most
   authoritative document (audited accounts before a CIM). Nothing is chosen: the record shows
   both values, their sources, and the explanations the data supports, and waits for the
   analyst.

Figures in different stated currencies are not compared; they are listed as not comparable.

Records are kept in step with the facts by ``sync``: new disagreements are opened; a
resolved record whose figures change is reopened; a record whose disagreement has gone is
deleted if still open, or marked ``obsolete`` if it was resolved, so a resolution is never lost.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.db.models import DealRoomModel, DiscrepancyModel

from .builder import SCALE_FACTOR
from .metrics import label_for
from .repository import FactRepository, FactView

RELATIVE_TOLERANCE = 0.005
LOW_CONFIDENCE = 0.7

# Most authoritative first. Decides which document represents a group and which side is "A".
AUTHORITY = (
    "audited_financials",
    "annual_report",
    "historical_financials",
    "management_accounts",
    "financial_model",
    "cim",
    "management_presentation",
    "management_adjustment_schedule",
    "customer_data",
    "legal_contract",
    "other",
)
AUDITED = frozenset({"audited_financials", "annual_report"})
RESOLUTIONS = ("a_correct", "b_correct", "both_valid", "neither")


@dataclass(slots=True)
class Finding:
    metric: str
    period_label: str
    a: FactView
    b: FactView
    reasons: list[dict[str, str]]

    @property
    def signature(self) -> str:
        key = f"{self.metric}|{self.period_label}|{self.a.fact.id}|{self.b.fact.id}"
        return hashlib.sha256(key.encode()).hexdigest()[:64]


@dataclass(slots=True)
class ReconciliationResult:
    findings: list[Finding] = field(default_factory=list)
    # Periods missing between a metric's first and last fiscal year: {metric: [2023, ...]}
    gaps: dict[str, list[int]] = field(default_factory=dict)
    # Comparisons skipped, and why.
    not_comparable: list[str] = field(default_factory=list)
    compared_groups: int = 0


def _authority(view: FactView) -> int:
    kind = view.document.document_type or "other"
    return AUTHORITY.index(kind) if kind in AUTHORITY else len(AUTHORITY)


def _agree(x: FactView, y: FactView) -> bool:
    a, b = x.current_value, y.current_value
    assert a is not None and b is not None
    coarser = max(SCALE_FACTOR[x.fact.scale or "ones"], SCALE_FACTOR[y.fact.scale or "ones"])
    tolerance = max(RELATIVE_TOLERANCE * max(abs(a), abs(b)), 0.5 * coarser)
    return abs(a - b) <= tolerance


def _reasons(a: FactView, b: FactView) -> list[dict[str, str]]:
    reasons: list[dict[str, str]] = []
    kinds = {a.document.document_type, b.document.document_type}
    if kinds & AUDITED and kinds - AUDITED:
        reasons.append(
            {
                "code": "management_vs_audited",
                "text": "One figure is from audited accounts, the other from a management "
                "document, which may include adjustments, later information or a different "
                "definition.",
            }
        )
    if a.fact.basis and b.fact.basis and a.fact.basis != b.fact.basis:
        reasons.append(
            {
                "code": "basis_differs",
                "text": f"The figures are on different bases ({a.fact.basis} vs {b.fact.basis}).",
            }
        )
    elif not (a.fact.basis and b.fact.basis):
        reasons.append(
            {
                "code": "basis_unknown",
                "text": "At least one figure does not say whether it is actual, projected "
                "or budget.",
            }
        )
    if "calculated" in (a.fact.classification, b.fact.classification):
        reasons.append(
            {
                "code": "calculated",
                "text": "One figure is calculated from other lines rather than reported directly.",
            }
        )
    if a.current_value and b.current_value:
        ratio = max(abs(a.current_value), abs(b.current_value)) / max(
            min(abs(a.current_value), abs(b.current_value)), 1e-9
        )
        for factor in (1e3, 1e6):
            if abs(ratio / factor - 1) < 0.05:
                reasons.append(
                    {
                        "code": "unit_factor",
                        "text": f"The values differ by a factor of about {factor:,.0f}: a "
                        "stated unit (thousands vs millions) may be wrong.",
                    }
                )
    if min(a.fact.confidence, b.fact.confidence) < LOW_CONFIDENCE:
        reasons.append(
            {
                "code": "low_confidence",
                "text": "One figure was read with low confidence (for example by OCR); check it "
                "against the page.",
            }
        )
    if "corrected" in (a.status, b.status):
        reasons.append(
            {
                "code": "analyst_corrected",
                "text": "One figure has been corrected by an analyst.",
            }
        )
    if not reasons:
        reasons.append(
            {
                "code": "unexplained",
                "text": "Nothing in the data explains the difference; ask management or check how "
                "each document defines the figure.",
            }
        )
    return reasons


def reconcile(views: list[FactView]) -> ReconciliationResult:
    result = ReconciliationResult()
    groups: dict[tuple[str, str], dict[str, FactView]] = defaultdict(dict)
    for item in views:
        if item.status == "rejected" or item.current_value is None:
            continue
        key = (item.fact.metric, item.fact.period_label or "")
        current = groups[key].get(item.document.id)
        # One figure per document: reported before calculated.
        if current is None or (
            current.fact.classification == "calculated" and item.fact.classification != "calculated"
        ):
            groups[key][item.document.id] = item

    for (metric, period), per_document in sorted(groups.items()):
        candidates = list(per_document.values())
        currencies = {c.fact.currency for c in candidates if c.fact.currency}
        if len(currencies) > 1:
            result.not_comparable.append(
                f"{label_for(metric)} {period}: stated in different currencies "
                f"({', '.join(sorted(currencies))})."
            )
            continue
        if len(candidates) < 2:
            continue
        result.compared_groups += 1
        clusters: list[list[FactView]] = []
        for candidate in sorted(candidates, key=_authority):
            for cluster in clusters:
                if _agree(cluster[0], candidate):
                    cluster.append(candidate)
                    break
            else:
                clusters.append([candidate])
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                a, b = clusters[i][0], clusters[j][0]
                result.findings.append(Finding(metric, period, a, b, _reasons(a, b)))

    years: dict[str, set[int]] = defaultdict(set)
    for item in views:
        if item.status != "rejected" and item.fact.period_type == "FY" and item.fact.fiscal_year:
            years[item.fact.metric].add(item.fact.fiscal_year)
    for metric, present in years.items():
        missing = [y for y in range(min(present), max(present) + 1) if y not in present]
        if missing:
            result.gaps[metric] = missing
    return result


def _now() -> datetime:
    return datetime.now(UTC)


def sync(session: Session, deal: DealRoomModel) -> ReconciliationResult:
    """Recompute the deal's discrepancies and bring the stored records in line. The caller
    commits."""

    result = reconcile(FactRepository(session).for_deal_unscoped(deal.id))
    existing = {
        record.signature: record
        for record in session.execute(
            select(DiscrepancyModel).where(DiscrepancyModel.deal_room_id == deal.id)
        ).scalars()
    }
    activity = ActivityRepository(session)
    found: set[str] = set()
    for finding in result.findings:
        a_value = finding.a.current_value
        b_value = finding.b.current_value
        assert a_value is not None and b_value is not None
        difference = b_value - a_value
        pct = difference / abs(a_value) if a_value else None
        record = existing.get(finding.signature)
        found.add(finding.signature)
        if record is None:
            record = DiscrepancyModel(
                organization_id=deal.organization_id,
                deal_room_id=deal.id,
                signature=finding.signature,
                metric=finding.metric,
                period_label=finding.period_label,
                fact_a_id=finding.a.fact.id,
                fact_b_id=finding.b.fact.id,
                value_a=a_value,
                value_b=b_value,
                difference=difference,
                pct_difference=pct,
                reasons=finding.reasons,
                status="open",
            )
            session.add(record)
            session.flush()
            activity.record_for(
                deal.organization_id,
                None,
                "discrepancy.opened",
                "discrepancy",
                record.id,
                deal_room_id=deal.id,
                details={"metric": finding.metric, "period": finding.period_label},
            )
            continue
        changed = (record.value_a, record.value_b) != (a_value, b_value)
        record.value_a, record.value_b = a_value, b_value
        record.difference, record.pct_difference = difference, pct
        record.reasons = finding.reasons
        if record.status == "obsolete" or (record.status == "resolved" and changed):
            record.status = "open"
            record.resolution = None
            activity.record_for(
                deal.organization_id,
                None,
                "discrepancy.reopened",
                "discrepancy",
                record.id,
                deal_room_id=deal.id,
                details={"metric": record.metric, "period": record.period_label},
            )
    for signature, record in existing.items():
        if signature in found:
            continue
        if record.status == "open":
            session.delete(record)
        elif record.status == "resolved":
            record.status = "obsolete"
    session.flush()
    return result


def resolve(
    session: Session,
    record: DiscrepancyModel,
    resolution: str,
    note: str,
    actor_id: str,
) -> None:
    if resolution not in RESOLUTIONS:
        raise ValueError(f"Resolution must be one of: {', '.join(RESOLUTIONS)}.")
    if not note.strip():
        raise ValueError("Record why: a resolution needs a note.")
    record.status = "resolved"
    record.resolution = resolution
    record.resolution_note = note.strip()
    record.resolved_by = actor_id
    record.resolved_at = _now()
    ActivityRepository(session).record_for(
        record.organization_id,
        actor_id,
        "discrepancy.resolved",
        "discrepancy",
        record.id,
        deal_room_id=record.deal_room_id,
        details={"metric": record.metric, "period": record.period_label, "resolution": resolution},
    )
    session.flush()


def reconcile_deals(session: Session, deal_room_ids: set[str | None]) -> None:
    """Re-run reconciliation for each deal given (None is ignored). The caller commits."""

    for deal_room_id in deal_room_ids:
        if deal_room_id is None:
            continue
        deal = session.get(DealRoomModel, deal_room_id)
        if deal is not None:
            sync(session, deal)


__all__ = [
    "RESOLUTIONS",
    "Finding",
    "ReconciliationResult",
    "reconcile",
    "reconcile_deals",
    "resolve",
    "sync",
]
