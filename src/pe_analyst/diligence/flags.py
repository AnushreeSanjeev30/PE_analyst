"""Deterministic financial red flags (Phase 7).

Every flag is a fixed rule over the deal's reviewed figures, bridge and documents, with its
threshold stated in ``rule``, the numbers that tripped it in ``metrics``, and the exact
sources in ``evidence``. No model judgement and no estimation: if a rule's inputs are missing,
the rule does not fire (and nothing is assumed in their place).

Figures are the deal's *authoritative* current values (``evidence.bridge.authoritative``):
an analyst's resolution of a discrepancy first, else the most authoritative document; actuals
before projections. Rejected facts are never used, corrected facts use the corrected value.

Flags are recomputed on every read, so they follow the data. The analyst's disposition
(confirmed / dismissed, with a note) is stored by the flag's ``signature`` and survives
recomputation; a dismissed flag stays dismissed while it still fires.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import DealRoomModel, DocumentModel, RedFlagReviewModel
from pe_analyst.document_intelligence.extraction import Cell, ProcessedDocument, Table
from pe_analyst.document_intelligence.schemas import display_name
from pe_analyst.evidence.bridge import PeriodBridge, authoritative
from pe_analyst.evidence.metrics import label_for
from pe_analyst.evidence.repository import FactView

from .context import DealContext
from .formatting import money, percent

# Thresholds. Changing one changes which flags fire; each is quoted in the flag's ``rule``.
ADJUSTMENTS_MEDIUM, ADJUSTMENTS_HIGH = 0.10, 0.20
HIGH_SCRUTINY_HIGH = 0.05
DISCREPANCY_MEDIUM, DISCREPANCY_HIGH = 0.02, 0.05
KEY_METRICS = frozenset({"revenue", "ebitda", "adjusted_ebitda", "gross_profit", "net_income"})
MARGIN_DROP = 0.02
REVENUE_DROP_HIGH = 0.05
CASH_CONVERSION_MEDIUM, CASH_CONVERSION_HIGH = 0.70, 0.50
CAPEX_TO_DA = 0.70
LEVERAGE_MEDIUM, LEVERAGE_HIGH = 4.0, 6.0
PROJECTION_STEP_UP = 0.05
CUSTOMER_MEDIUM, CUSTOMER_HIGH = 0.10, 0.20
CUSTOMER_TEXT = 0.25
LOW_CONFIDENCE = 0.7

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
FLAG_STATUSES = ("open", "confirmed", "dismissed")
RECURRING_CATEGORIES = frozenset({"non_recurring", "legal_litigation", "restructuring"})


class FlagEvidence(BaseModel):
    document_id: str
    document_name: str
    locator: dict[str, Any]
    excerpt: str


class RedFlag(BaseModel):
    signature: str
    code: str
    category: str
    severity: str
    title: str
    detail: str
    rule: str
    period_label: str | None
    metrics: dict[str, float | None]
    evidence: list[FlagEvidence]
    status: str = "open"
    review_note: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None


class FlagReviewError(ValueError):
    pass


def _signature(code: str, *key: object) -> str:
    raw = "|".join([code, *(str(k) for k in key)])
    return hashlib.sha256(raw.encode()).hexdigest()[:64]


def _fact_evidence(view: FactView | None) -> list[FlagEvidence]:
    if view is None:
        return []
    return [
        FlagEvidence(
            document_id=view.document.id,
            document_name=display_name(view.document.file_name),
            locator=view.fact.locator,
            excerpt=f"{view.fact.raw_label} {view.fact.period_label}: "
            f"{view.current_reported_value:,.6g}"
            + (f" ({view.fact.scale})" if view.fact.scale else ""),
        )
    ]


class _Figures:
    """The deal's authoritative value of each metric per fiscal-year period."""

    def __init__(self, context: DealContext) -> None:
        self.views = context.views
        self.discrepancies = context.visible_discrepancies()
        self._cache: dict[tuple[str, str], tuple[FactView, str] | None] = {}
        self.periods: dict[str, set[str]] = defaultdict(set)
        for view in self.views:
            if view.fact.period_type == "FY" and view.fact.period_label:
                self.periods[view.fact.metric].add(view.fact.period_label)

    def view(self, metric: str, period: str) -> FactView | None:
        key = (metric, period)
        if key not in self._cache:
            self._cache[key] = authoritative(self.views, metric, period, self.discrepancies)
        found = self._cache[key]
        return found[0] if found else None

    def value(self, metric: str, period: str) -> float | None:
        view = self.view(metric, period)
        return view.current_value if view else None

    def actual(self, metric: str, period: str) -> bool:
        view = self.view(metric, period)
        return view is not None and view.fact.basis not in ("projected", "budget")

    def years(self, *metrics: str) -> list[str]:
        common = set.intersection(*(self.periods[m] for m in metrics)) if metrics else set()
        return sorted(common, key=lambda p: (len(p), p))

    def currency(self) -> str | None:
        return next((v.fact.currency for v in self.views if v.fact.currency), None)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _bridge_flags(periods: list[PeriodBridge], currency: str | None) -> list[RedFlag]:
    flags: list[RedFlag] = []
    occurrences: dict[str, list[str]] = defaultdict(list)
    for period in periods:
        base = period.base.value if period.base else None
        primary = next((s for s in period.sources if s.primary), None)
        bridge_evidence = (
            [
                FlagEvidence(
                    document_id=primary.document_id,
                    document_name=primary.document_name,
                    locator=primary.locator,
                    excerpt=f"{primary.start_label} to {primary.end_label}, {period.period_label}",
                )
            ]
            if primary
            else []
        )
        share = period.adjustments_pct_of_base
        if share is not None and share >= ADJUSTMENTS_MEDIUM:
            flags.append(
                RedFlag(
                    signature=_signature("adjustments_share", period.period_label),
                    code="adjustments_share",
                    category="earnings_quality",
                    severity="high" if share >= ADJUSTMENTS_HIGH else "medium",
                    title=f"Management adjustments are {percent(share)} of reported EBITDA",
                    detail="Management adds "
                    f"{money(period.management_adjustments_total, period.scale, currency)} "
                    f"to reported EBITDA of {money(base, period.scale, currency)} in "
                    f"{period.period_label}. The larger the add-backs, the more of the price "
                    "rests on figures that are not in the accounts.",
                    rule=f"Adjustments / reported EBITDA >= {ADJUSTMENTS_MEDIUM:.0%} (high from "
                    f"{ADJUSTMENTS_HIGH:.0%}).",
                    period_label=period.period_label,
                    metrics={
                        "adjustments": period.management_adjustments_total,
                        "reported_ebitda": base,
                        "share": share,
                    },
                    evidence=bridge_evidence,
                )
            )
        for source in period.sources:
            if not source.foots:
                flags.append(
                    RedFlag(
                        signature=_signature("bridge_does_not_foot", source.bridge_id),
                        code="bridge_does_not_foot",
                        category="data_integrity",
                        severity="high",
                        title=f"{source.document_name}: the EBITDA bridge does not add up",
                        detail=f"{source.start_label} plus the listed adjustments differs from "
                        f"{source.end_label} by {source.footing_difference:g} (as written). An "
                        "adjustment may be missing from the schedule, or a total is wrong.",
                        rule="Start + adjustments must equal the stated adjusted EBITDA "
                        "(within 0.5% or half a unit).",
                        period_label=period.period_label,
                        metrics={"difference": source.footing_difference},
                        evidence=[
                            FlagEvidence(
                                document_id=source.document_id,
                                document_name=source.document_name,
                                locator=source.locator,
                                excerpt=f"{source.start_label} ... {source.end_label}",
                            )
                        ],
                    )
                )
        high = [i for i in period.items if i.scrutiny == "high" and i.state != "rejected"]
        high_total = sum(i.management_amount or i.diligence_amount or 0.0 for i in high)
        if high:
            heavy = bool(base) and high_total / base >= HIGH_SCRUTINY_HIGH  # type: ignore[operator]
            flags.append(
                RedFlag(
                    signature=_signature("forward_looking_adjustments", period.period_label),
                    code="forward_looking_adjustments",
                    category="earnings_quality",
                    severity="high" if heavy else "medium",
                    title="Pro forma, run-rate or synergy add-backs",
                    detail=f"{len(high)} adjustments ({', '.join(i.label for i in high)}) total "
                    f"{money(high_total, period.scale, currency)}. They describe earnings the "
                    "business has not yet made; buyers usually need signed contracts or "
                    "completed actions to accept them.",
                    rule="Any pro forma, run-rate or synergy adjustment (high from "
                    f"{HIGH_SCRUTINY_HIGH:.0%} of reported EBITDA).",
                    period_label=period.period_label,
                    metrics={"total": high_total, "reported_ebitda": base},
                    evidence=[_source_evidence(i.sources[0]) for i in high if i.sources],
                )
            )
        for item in period.items:
            if item.origin != "management":
                continue
            if item.category in RECURRING_CATEGORIES and item.state != "rejected":
                occurrences[item.key].append(period.period_label)
            if item.category == "related_party" and item.state != "rejected":
                flags.append(
                    RedFlag(
                        signature=_signature("related_party", period.period_label, item.key),
                        code="related_party",
                        category="earnings_quality",
                        severity="medium",
                        title=f"Related-party adjustment: {item.label}",
                        detail=f"Management adjusts EBITDA by "
                        f"{money(item.management_amount, period.scale, currency)} for a "
                        "related-party arrangement. Whether the adjusted terms are at market "
                        "rates needs independent support.",
                        rule="Any adjustment categorized as related-party terms.",
                        period_label=period.period_label,
                        metrics={"amount": item.management_amount},
                        evidence=[_source_evidence(s) for s in item.sources[:2]]
                        + [_mention_evidence(m) for m in item.mentions[:2]],
                    )
                )
            if not item.consistent or item.missing_from:
                amounts = ", ".join(
                    f"{s.document_name}: {money(s.value, s.scale, currency)}" for s in item.sources
                )
                missing = f" Not in: {', '.join(item.missing_from)}." if item.missing_from else ""
                flags.append(
                    RedFlag(
                        signature=_signature(
                            "adjustment_inconsistent", period.period_label, item.key
                        ),
                        code="adjustment_inconsistent",
                        category="earnings_quality",
                        severity="medium",
                        title=f"Adjustment differs between documents: {item.label}",
                        detail=f"{amounts}.{missing} Management's adjustments should be the same "
                        "in every document they give you.",
                        rule="The same adjustment has different amounts in two documents, or "
                        "appears in some bridges for the period and not others.",
                        period_label=period.period_label,
                        metrics={"management_amount": item.management_amount},
                        evidence=[_source_evidence(s) for s in item.sources],
                    )
                )
    for key, years in occurrences.items():
        if len(years) < 2:
            continue
        label = next(i.label for p in periods for i in p.items if i.key == key)
        flags.append(
            RedFlag(
                signature=_signature("recurring_one_off", key),
                code="recurring_one_off",
                category="earnings_quality",
                severity="medium",
                title=f"A 'non-recurring' item recurs: {label}",
                detail=f"Management adds it back in {', '.join(years)}. A cost that occurs every "
                "year is part of running the business.",
                rule="An adjustment categorized as one-off, legal or restructuring appears in "
                "two or more periods.",
                period_label=None,
                metrics={"periods": float(len(years))},
                evidence=[
                    _source_evidence(i.sources[0])
                    for p in periods
                    for i in p.items
                    if i.key == key and i.sources
                ],
            )
        )
    return flags


def _source_evidence(source: Any) -> FlagEvidence:
    return FlagEvidence(
        document_id=source.document_id,
        document_name=source.document_name,
        locator=source.locator,
        excerpt=f"{source.label}: {source.raw_text}",
    )


def _mention_evidence(mention: Any) -> FlagEvidence:
    return FlagEvidence(
        document_id=mention.document_id,
        document_name=mention.document_name,
        locator=mention.locator,
        excerpt=mention.excerpt,
    )


def _discrepancy_flags(context: DealContext, currency: str | None) -> list[RedFlag]:
    views = {view.fact.id: view for view in context.views}
    flags: list[RedFlag] = []
    for record in context.visible_discrepancies():
        if record.status != "open" or record.pct_difference is None:
            continue
        pct = abs(record.pct_difference)
        if pct < DISCREPANCY_MEDIUM:
            continue
        high = pct >= DISCREPANCY_HIGH and record.metric in KEY_METRICS
        a, b = views.get(record.fact_a_id), views.get(record.fact_b_id)
        names = [display_name(v.document.file_name) for v in (a, b) if v]
        flags.append(
            RedFlag(
                signature=_signature("material_discrepancy", record.signature),
                code="material_discrepancy",
                category="reconciliation",
                severity="high" if high else "medium",
                title=f"{label_for(record.metric)} {record.period_label} differs by "
                f"{percent(pct)} between documents",
                detail=f"{' and '.join(names)} give {money(record.value_a, None, currency)} and "
                f"{money(record.value_b, None, currency)}. Until it is resolved, it is not "
                "clear which figure the valuation should use.",
                rule=f"An open discrepancy of {DISCREPANCY_MEDIUM:.0%} or more (high from "
                f"{DISCREPANCY_HIGH:.0%} on revenue, EBITDA, gross profit or net income).",
                period_label=record.period_label,
                metrics={
                    "value_a": record.value_a,
                    "value_b": record.value_b,
                    "pct_difference": record.pct_difference,
                },
                evidence=_fact_evidence(a) + _fact_evidence(b),
            )
        )
    return flags


def _performance_flags(figures: _Figures, currency: str | None) -> list[RedFlag]:
    flags: list[RedFlag] = []

    def actual_years(*metrics: str) -> list[str]:
        return [p for p in figures.years(*metrics) if all(figures.actual(m, p) for m in metrics)]

    # Revenue decline and margin erosion, year on year (actuals).
    revenue_years = actual_years("revenue")
    for before, after in zip(revenue_years, revenue_years[1:], strict=False):
        r0, r1 = figures.value("revenue", before), figures.value("revenue", after)
        if r0 and r1 is not None and r1 < r0:
            drop = (r0 - r1) / r0
            flags.append(
                RedFlag(
                    signature=_signature("revenue_decline", after),
                    code="revenue_decline",
                    category="financial_performance",
                    severity="high" if drop >= REVENUE_DROP_HIGH else "medium",
                    title=f"Revenue fell {percent(drop)} in {after}",
                    detail=f"Revenue was {money(r0, None, currency)} in {before} and "
                    f"{money(r1, None, currency)} in {after}.",
                    rule=f"Actual revenue lower than the prior year (high from a "
                    f"{REVENUE_DROP_HIGH:.0%} fall).",
                    period_label=after,
                    metrics={"before": r0, "after": r1, "change": -drop},
                    evidence=_fact_evidence(figures.view("revenue", before))
                    + _fact_evidence(figures.view("revenue", after)),
                )
            )
    for metric, name in (("gross_profit", "Gross margin"), ("ebitda", "EBITDA margin")):
        years = actual_years("revenue", metric)
        for before, after in zip(years, years[1:], strict=False):
            r0, r1 = figures.value("revenue", before), figures.value("revenue", after)
            m0, m1 = figures.value(metric, before), figures.value(metric, after)
            if not r0 or not r1 or m0 is None or m1 is None:
                continue
            drop = m0 / r0 - m1 / r1
            if drop >= MARGIN_DROP:
                flags.append(
                    RedFlag(
                        signature=_signature("margin_decline", metric, after),
                        code="margin_decline",
                        category="financial_performance",
                        severity="medium",
                        title=f"{name} fell {drop * 100:.1f} points in {after}",
                        detail=f"{name} was {percent(m0 / r0)} in {before} and "
                        f"{percent(m1 / r1)} in {after}.",
                        rule=f"A fall of {MARGIN_DROP * 100:.0f} percentage points or more year "
                        "on year (actuals).",
                        period_label=after,
                        metrics={"before": m0 / r0, "after": m1 / r1},
                        evidence=_fact_evidence(figures.view(metric, after))
                        + _fact_evidence(figures.view("revenue", after)),
                    )
                )

    for period in actual_years("operating_cash_flow", "ebitda"):
        cash, ebitda = figures.value("operating_cash_flow", period), figures.value("ebitda", period)
        if cash is None or not ebitda or ebitda <= 0:
            continue
        conversion = cash / ebitda
        if conversion < CASH_CONVERSION_MEDIUM:
            flags.append(
                RedFlag(
                    signature=_signature("cash_conversion", period),
                    code="cash_conversion",
                    category="cash",
                    severity="high" if conversion < CASH_CONVERSION_HIGH else "medium",
                    title=f"Only {percent(conversion, 0)} of EBITDA became operating cash "
                    f"in {period}",
                    detail=f"Operating cash flow {money(cash, None, currency)} against EBITDA "
                    f"{money(ebitda, None, currency)}. Low conversion can mean working capital is "
                    "absorbing cash or that earnings include non-cash items.",
                    rule=f"Operating cash flow / EBITDA below {CASH_CONVERSION_MEDIUM:.0%} (high "
                    f"below {CASH_CONVERSION_HIGH:.0%}).",
                    period_label=period,
                    metrics={
                        "operating_cash_flow": cash,
                        "ebitda": ebitda,
                        "conversion": conversion,
                    },
                    evidence=_fact_evidence(figures.view("operating_cash_flow", period))
                    + _fact_evidence(figures.view("ebitda", period)),
                )
            )

    for period in actual_years("capital_expenditure", "depreciation_amortization"):
        capex = figures.value("capital_expenditure", period)
        da = figures.value("depreciation_amortization", period)
        if capex is None or not da or da <= 0:
            continue
        if capex < CAPEX_TO_DA * da:
            flags.append(
                RedFlag(
                    signature=_signature("capex_below_depreciation", period),
                    code="capex_below_depreciation",
                    category="cash",
                    severity="low",
                    title=f"Capital expenditure is {percent(capex / da, 0)} of depreciation "
                    f"in {period}",
                    detail=f"Capex {money(capex, None, currency)} against D&A "
                    f"{money(da, None, currency)}. Sustained underinvestment flatters cash flow "
                    "and may need catching up after the deal.",
                    rule=f"Capex below {CAPEX_TO_DA:.0%} of depreciation and amortization.",
                    period_label=period,
                    metrics={"capex": capex, "depreciation_amortization": da},
                    evidence=_fact_evidence(figures.view("capital_expenditure", period))
                    + _fact_evidence(figures.view("depreciation_amortization", period)),
                )
            )

    for period in figures.years("ebitda"):
        ebitda = figures.value("ebitda", period)
        debt_metric = next(
            (m for m in ("total_debt", "long_term_debt") if figures.value(m, period) is not None),
            None,
        )
        if debt_metric is None or not ebitda or ebitda <= 0 or not figures.actual("ebitda", period):
            continue
        debt = figures.value(debt_metric, period) or 0.0
        leverage = debt / ebitda
        if leverage > LEVERAGE_MEDIUM:
            flags.append(
                RedFlag(
                    signature=_signature("leverage", period),
                    code="leverage",
                    category="leverage",
                    severity="high" if leverage > LEVERAGE_HIGH else "medium",
                    title=f"Debt is {leverage:.1f}x EBITDA in {period}",
                    detail=f"{label_for(debt_metric)} {money(debt, None, currency)} against EBITDA "
                    f"{money(ebitda, None, currency)}.",
                    rule=f"Debt / EBITDA above {LEVERAGE_MEDIUM:.0f}x (high above "
                    f"{LEVERAGE_HIGH:.0f}x).",
                    period_label=period,
                    metrics={"debt": debt, "ebitda": ebitda, "leverage": leverage},
                    evidence=_fact_evidence(figures.view(debt_metric, period))
                    + _fact_evidence(figures.view("ebitda", period)),
                )
            )

    # Projections that step up from the track record.
    all_years = figures.years("revenue")
    actual = [p for p in all_years if figures.actual("revenue", p)]
    projected = [p for p in all_years if not figures.actual("revenue", p)]
    growth = [
        (figures.value("revenue", b) or 0) / (figures.value("revenue", a) or 1) - 1
        for a, b in zip(actual, actual[1:], strict=False)
        if figures.value("revenue", a)
    ]
    if growth and actual and projected:
        first = next((p for p in projected if p > actual[-1]), None)
        last_actual = figures.value("revenue", actual[-1])
        planned = figures.value("revenue", first) if first else None
        if first and last_actual and planned is not None:
            step = planned / last_actual - 1
            best = max(growth)
            if step - best > PROJECTION_STEP_UP:
                flags.append(
                    RedFlag(
                        signature=_signature("projection_step_up", first),
                        code="projection_step_up",
                        category="financial_performance",
                        severity="medium",
                        title=f"{first} revenue plan grows {percent(step)}, above any year "
                        "on record",
                        detail=f"The best actual growth was {percent(best)}. The plan assumes "
                        f"{percent(step)}; ask what changes to make that happen.",
                        rule=f"First projected year's growth exceeds the best actual year by more "
                        f"than {PROJECTION_STEP_UP * 100:.0f} points.",
                        period_label=first,
                        metrics={"planned_growth": step, "best_actual_growth": best},
                        evidence=_fact_evidence(figures.view("revenue", first))
                        + _fact_evidence(figures.view("revenue", actual[-1])),
                    )
                )
    return flags


_CUSTOMER_TEXT = re.compile(
    r"(\d{1,3}(?:\.\d+)?)\s*%\s+of\s+(?:[\w\-]+\s+){0,3}(?:revenue|sales)", re.I
)


def _customer_flags(context: DealContext) -> list[RedFlag]:
    flags: list[RedFlag] = []
    for document, extraction in context.extractions:
        for table in extraction.tables:
            found = _largest_customer(table)
            if found is None:
                continue
            share, cell, name = found
            if share < CUSTOMER_MEDIUM:
                continue
            flags.append(
                RedFlag(
                    signature=_signature("customer_concentration", document.family_id, table.id),
                    code="customer_concentration",
                    category="customers",
                    severity="high" if share >= CUSTOMER_HIGH else "medium",
                    title=f"Largest customer is {percent(share)} of revenue",
                    detail=f"{name} accounts for {percent(share)} of revenue in "
                    f"{display_name(document.file_name)}. Losing or repricing one customer "
                    "would move earnings materially.",
                    rule=f"Largest customer's share of revenue at least {CUSTOMER_MEDIUM:.0%} "
                    f"(high from {CUSTOMER_HIGH:.0%}).",
                    period_label=None,
                    metrics={"largest_share": share},
                    evidence=[
                        FlagEvidence(
                            document_id=document.id,
                            document_name=display_name(document.file_name),
                            locator=cell.locator.model_dump(),
                            excerpt=f"{name}: {cell.text}",
                        )
                    ],
                )
            )
    if flags:
        return flags
    # No customer table: what the documents say in words.
    for document, extraction in context.extractions:
        for block in extraction.text_blocks:
            for line in block.text.splitlines():
                if "customer" not in line.lower():
                    continue
                match = _CUSTOMER_TEXT.search(line)
                if not match:
                    continue
                share = float(match.group(1)) / 100
                if share < CUSTOMER_TEXT:
                    continue
                return [
                    RedFlag(
                        signature=_signature("customer_concentration_text", document.family_id),
                        code="customer_concentration",
                        category="customers",
                        severity="medium",
                        title=f"Customers named as {percent(share, 0)} of revenue",
                        detail=f"{display_name(document.file_name)}: “{line.strip()}” "
                        "Ask for revenue by customer to measure the concentration.",
                        rule=f"A statement that customers account for {CUSTOMER_TEXT:.0%} or more "
                        "of revenue (used only when no customer table is available).",
                        period_label=None,
                        metrics={"stated_share": share},
                        evidence=[
                            FlagEvidence(
                                document_id=document.id,
                                document_name=display_name(document.file_name),
                                locator=block.locator.model_dump(),
                                excerpt=line.strip()[:240],
                            )
                        ],
                    )
                ]
    return []


_EXCLUDED_ROWS = re.compile(r"\b(total|all other|others?|remaining|rest)\b", re.I)


def _largest_customer(table: Table) -> tuple[float, Cell, str] | None:
    rows: dict[int, list[Cell]] = defaultdict(list)
    for cell in table.cells:
        rows[cell.row].append(cell)
    if not rows:
        return None
    header_row = min(rows)
    headers = {c.column: c.text.lower() for c in rows[header_row]}
    if "customer" not in headers.get(0, "") and "client" not in headers.get(0, ""):
        return None
    share_col = next(
        (c for c, text in headers.items() if c > 0 and ("share" in text or "%" in text)), None
    )
    value_col = next(
        (c for c, text in headers.items() if c > 0 and c != share_col and "revenue" in text), None
    )
    best: tuple[float, Cell, str] | None = None
    total: float | None = None
    candidates: list[tuple[str, Cell]] = []
    for row, cells in rows.items():
        if row == header_row:
            continue
        label = next((c.text for c in cells if c.column == 0), "")
        wanted = share_col if share_col is not None else value_col
        found = next((c for c in cells if c.column == wanted and c.number is not None), None)
        if found is None:
            continue
        if re.search(r"\btotal\b", label, re.I):
            total = found.number
            continue
        if _EXCLUDED_ROWS.search(label):
            continue
        candidates.append((label, found))
    for label, cell in candidates:
        assert cell.number is not None
        if share_col is not None:
            share = cell.number / 100 if "%" in cell.text or cell.number > 1 else cell.number
        elif total:
            share = cell.number / total
        else:
            continue
        if best is None or share > best[0]:
            best = (share, cell, label)
    return best


def _data_flags(context: DealContext) -> list[RedFlag]:
    flags: list[RedFlag] = []
    pending_low = [
        v for v in context.views if v.status == "pending" and v.fact.confidence < LOW_CONFIDENCE
    ]
    if pending_low:
        flags.append(
            RedFlag(
                signature=_signature("unreviewed_low_confidence"),
                code="unreviewed_low_confidence",
                category="data_integrity",
                severity="low",
                title=f"{len(pending_low)} figures read with low confidence are not yet reviewed",
                detail="These were read by OCR, from hidden cells, or from chart labels. Check "
                "each against its source before relying on it.",
                rule=f"Pending facts with confidence below {LOW_CONFIDENCE:.0%}.",
                period_label=None,
                metrics={"count": float(len(pending_low))},
                evidence=[e for v in pending_low[:5] for e in _fact_evidence(v)],
            )
        )
    for document, extraction in context.extractions:
        flags.extend(_spreadsheet_flags(document, extraction))
        flags.extend(_audit_flags(document, extraction))
    gaps = context.reconciliation.gaps
    if gaps:
        listed = "; ".join(
            f"{label_for(m)}: {', '.join(f'FY{y}' for y in years)}"
            for m, years in sorted(gaps.items())
        )
        flags.append(
            RedFlag(
                signature=_signature("missing_periods", *sorted(gaps)),
                code="missing_periods",
                category="data_integrity",
                severity="low",
                title="Some years are missing from the figures",
                detail=f"No figure for {listed}. Ask for the missing periods so trends are "
                "complete.",
                rule="A gap between a metric's first and last fiscal year.",
                period_label=None,
                metrics={"metrics": float(len(gaps))},
                evidence=[],
            )
        )
    return flags


def _spreadsheet_flags(document: DocumentModel, extraction: ProcessedDocument) -> list[RedFlag]:
    flags: list[RedFlag] = []
    name = display_name(document.file_name)
    sums = [w for w in extraction.warnings if "differs from the sum" in w]
    if sums:
        flags.append(
            RedFlag(
                signature=_signature("spreadsheet_totals", document.family_id),
                code="spreadsheet_totals",
                category="data_integrity",
                severity="medium",
                title=f"{name}: saved totals disagree with their rows",
                detail=" ".join(sums[:3]),
                rule="A SUM formula's saved result differs from the sum of its range.",
                period_label=None,
                metrics={"count": float(len(sums))},
                evidence=[],
            )
        )
    hidden = [w for w in extraction.warnings if "hidden" in w.lower()]
    if hidden:
        flags.append(
            RedFlag(
                signature=_signature("hidden_content", document.family_id),
                code="hidden_content",
                category="data_integrity",
                severity="low",
                title=f"{name}: hidden rows, columns or sheets",
                detail=" ".join(hidden[:3]) + " Ask why they are hidden.",
                rule="A workbook hides rows, columns or sheets.",
                period_label=None,
                metrics={"count": float(len(hidden))},
                evidence=[],
            )
        )
    return flags


_AUDIT_TERMS = re.compile(
    r"material uncertainty|going concern|qualified opinion|except for the|adverse opinion|"
    r"disclaimer of opinion|emphasis of matter",
    re.I,
)


def _audit_flags(document: DocumentModel, extraction: ProcessedDocument) -> list[RedFlag]:
    if document.document_type not in ("audited_financials", "annual_report"):
        return []
    for block in extraction.text_blocks:
        for line in block.text.splitlines():
            match = _AUDIT_TERMS.search(line)
            if match:
                return [
                    RedFlag(
                        signature=_signature("audit_opinion", document.family_id),
                        code="audit_opinion",
                        category="data_integrity",
                        severity="high",
                        title=f"Audit report mentions “{match.group(0)}”",
                        detail=f"{display_name(document.file_name)}: “{line.strip()}” "
                        "Read the auditor's report in full.",
                        rule="The audited accounts contain going-concern, qualification or "
                        "emphasis-of-matter wording.",
                        period_label=None,
                        metrics={},
                        evidence=[
                            FlagEvidence(
                                document_id=document.id,
                                document_name=display_name(document.file_name),
                                locator=block.locator.model_dump(),
                                excerpt=line.strip()[:240],
                            )
                        ],
                    )
                ]
    return []


# ---------------------------------------------------------------------------
# Evaluation and reviews
# ---------------------------------------------------------------------------


def evaluate(context: DealContext) -> list[RedFlag]:
    """Every flag that fires for the deal now, with its current disposition."""

    figures = _Figures(context)
    currency = figures.currency()
    flags = [
        *_discrepancy_flags(context, currency),
        *_bridge_flags(context.bridge.periods, currency),
        *_performance_flags(figures, currency),
        *_customer_flags(context),
        *_data_flags(context),
    ]
    unique: dict[str, RedFlag] = {}
    for flag in flags:
        unique.setdefault(flag.signature, flag)
    reviews = latest_reviews(context.session, context.deal.id)
    result = []
    for flag in unique.values():
        review = reviews.get(flag.signature)
        if review is not None:
            flag.status = review.status
            flag.review_note = review.note
            flag.reviewed_by = review.reviewer_id
            flag.reviewed_at = review.created_at
        result.append(flag)
    return sorted(
        result,
        key=lambda f: (
            f.status == "dismissed",
            SEVERITY_ORDER[f.severity],
            f.category,
            f.period_label or "",
            f.title,
        ),
    )


def latest_reviews(session: Session, deal_room_id: str) -> dict[str, RedFlagReviewModel]:
    latest: dict[str, RedFlagReviewModel] = {}
    for review in session.execute(
        select(RedFlagReviewModel)
        .where(RedFlagReviewModel.deal_room_id == deal_room_id)
        .order_by(RedFlagReviewModel.id)
    ).scalars():
        latest[review.signature] = review
    return latest


def review_flag(
    session: Session,
    deal: DealRoomModel,
    flag: RedFlag,
    user: UserPublic,
    status: str,
    note: str | None,
) -> RedFlagReviewModel:
    if status not in FLAG_STATUSES:
        raise FlagReviewError(f"Status must be one of: {', '.join(FLAG_STATUSES)}.")
    note = (note or "").strip() or None
    if status == "dismissed" and note is None:
        raise FlagReviewError("Say why: dismissing a flag needs a note.")
    review = RedFlagReviewModel(
        organization_id=deal.organization_id,
        deal_room_id=deal.id,
        signature=flag.signature,
        code=flag.code,
        status=status,
        note=note,
        reviewer_id=user.id,
    )
    session.add(review)
    session.flush()
    ActivityRepository(session).record(
        user,
        f"red_flag.{status}",
        "red_flag",
        flag.signature,
        deal_room_id=deal.id,
        details={"code": flag.code, "title": flag.title[:200]},
    )
    return review


__all__ = [
    "FLAG_STATUSES",
    "FlagEvidence",
    "FlagReviewError",
    "RedFlag",
    "evaluate",
    "latest_reviews",
    "review_flag",
]
