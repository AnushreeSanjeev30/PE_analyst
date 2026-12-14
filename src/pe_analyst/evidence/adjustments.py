"""Management EBITDA adjustments: finding them in documents, and what kind each one is.

A **bridge** is a table that starts with a reported EBITDA line and ends with an adjusted
EBITDA line ("Reported EBITDA 220 ... Adjusted EBITDA 265"). Every labelled line between them
with a figure is one **adjustment**, kept exactly as written (label, amount, sign, unit,
location). Nothing is inferred about lines outside such a table.

Each adjustment gets a **category** from its label, by rule (first match wins), and each
category a **scrutiny** level: how much evidence a buyer usually asks for before accepting it.
The analyst can recategorize; the rule's category stays on the adjustment row.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from pe_analyst.document_intelligence.extraction import Cell, ProcessedDocument
from pe_analyst.document_intelligence.financial_mapping import normalize_label

from .builder import SCALE_FACTOR, _context_year, _fiscal_year, _headers, _unit_for
from .metrics import metric_for

# (category, label, scrutiny, patterns). Order matters: the first match wins.
CATEGORIES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    (
        "transaction_costs",
        "Transaction costs",
        "low",
        (
            r"transaction",
            r"deal cost",
            r"due diligence",
            r"\bm&a\b",
            r"sale process",
            r"advis(?:or|er)y? fees",
            r"acquisition (?:costs|fees|expenses)",
        ),
    ),
    (
        "synergies",
        "Synergies and cost savings",
        "high",
        (r"synerg", r"cost[- ]saving", r"savings", r"efficienc"),
    ),
    (
        "pro_forma",
        "Pro forma / run-rate",
        "high",
        (
            r"pro[- ]?forma",
            r"run[- ]?rate",
            r"annuali[sz]",
            r"full[- ]year effect",
            r"acquisition",
            r"new contract",
            r"price increase",
        ),
    ),
    (
        "owner_compensation",
        "Owner and management compensation",
        "medium",
        (
            r"owner",
            r"founder",
            r"shareholder",
            r"director",
            r"management (?:fee|salar|bonus)",
            r"compensation",
            r"remuneration",
            r"salar",
        ),
    ),
    (
        "related_party",
        "Related-party terms",
        "medium",
        (r"related[- ]party", r"connected party", r"arm'?s[- ]length", r"market rent"),
    ),
    (
        "legal_litigation",
        "Legal and litigation",
        "medium",
        (r"legal", r"litigation", r"lawsuit", r"dispute", r"settlement", r"claim"),
    ),
    (
        "restructuring",
        "Restructuring and reorganisation",
        "medium",
        (r"restructur", r"redundanc", r"severance", r"reorgani[sz]", r"closure", r"relocation"),
    ),
    (
        "accounting",
        "Accounting and policy",
        "medium",
        (
            r"ifrs",
            r"gaap",
            r"\blease",
            r"fx\b",
            r"foreign exchange",
            r"share[- ]based",
            r"stock[- ]based",
            r"impairment",
            r"revaluation",
            r"provision",
        ),
    ),
    (
        "non_recurring",
        "Other non-recurring items",
        "medium",
        (
            r"one[- ]off",
            r"non[- ]?recurring",
            r"exceptional",
            r"extraordinary",
            r"unusual",
            r"consult",
        ),
    ),
)
OTHER = ("other", "Other", "medium")
CATEGORY_LABELS = {c[0]: c[1] for c in CATEGORIES} | {OTHER[0]: OTHER[1]}
SCRUTINY = {c[0]: c[2] for c in CATEGORIES} | {OTHER[0]: OTHER[2]}


def categorize(label: str) -> str:
    text = label.lower()
    for category, _, _, patterns in CATEGORIES:
        if any(re.search(pattern, text) for pattern in patterns):
            return category
    return OTHER[0]


def item_key(label: str) -> str:
    """How the same adjustment is recognised in two documents: the label, normalized."""

    return normalize_label(label)[:255]


@dataclass(slots=True)
class AdjustmentDraft:
    id: str
    position: int
    label: str
    item_key: str
    reported_amount: float
    raw_text: str
    scale: str | None
    value: float | None
    currency: str | None
    period_label: str
    fiscal_year: int | None
    category: str
    locator: dict[str, Any]
    method: str
    confidence: float


@dataclass(slots=True)
class BridgeDraft:
    id: str
    period_label: str
    fiscal_year: int | None
    start_label: str
    start_value: float
    end_label: str
    end_value: float
    scale: str | None
    currency: str | None
    locator: dict[str, Any]
    table_id: str
    method: str
    confidence: float
    adjustments: list[AdjustmentDraft] = field(default_factory=list)


def build_bridges(document: ProcessedDocument) -> list[BridgeDraft]:
    """Every reported-to-adjusted EBITDA bridge in a document, per period column."""

    bridges: list[BridgeDraft] = []
    for table in document.tables:
        rows: dict[int, list[Cell]] = defaultdict(list)
        for cell in table.cells:
            rows[cell.row].append(cell)
        labels: dict[int, Cell] = {}
        for row, cells in rows.items():
            label_cell = next((c for c in cells if c.column == 0 and c.number is None), None)
            if label_cell is not None:
                labels[row] = label_cell
        ordered = sorted(labels)
        start = next((r for r in ordered if metric_for(labels[r].text) == "ebitda"), None)
        if start is None:
            continue
        end = next(
            (r for r in ordered if r > start and metric_for(labels[r].text) == "adjusted_ebitda"),
            None,
        )
        if end is None:
            continue

        headers, _ = _headers(table)
        columns = {h.column: h.period_label for h in headers if h.period_label}
        if not columns:
            year = _context_year(table, document)
            value_columns = {
                c.column
                for c in table.cells
                if c.column > 0 and c.number is not None and start <= c.row <= end
            }
            if year is None or len(value_columns) != 1:
                continue
            columns = {value_columns.pop(): f"FY{year}"}
        unit = _unit_for(table, document)
        scale = unit.scale if unit else None
        currency = unit.currency if unit else None

        def number_at(
            row: int, column: int, rows: dict[int, list[Cell]] = rows
        ) -> Cell | None:
            return next((c for c in rows[row] if c.column == column and c.number is not None), None)

        for column, period in sorted(columns.items()):
            start_cell, end_cell = number_at(start, column), number_at(end, column)
            if (
                start_cell is None
                or end_cell is None
                or start_cell.number is None
                or end_cell.number is None
            ):
                continue
            bridge = BridgeDraft(
                id=str(uuid4()),
                period_label=period,
                fiscal_year=_fiscal_year(period),
                start_label=labels[start].text,
                start_value=start_cell.number,
                end_label=labels[end].text,
                end_value=end_cell.number,
                scale=scale,
                currency=currency,
                locator=table.locator.model_dump(),
                table_id=table.id,
                method=table.method,
                confidence=round(min(start_cell.confidence, end_cell.confidence), 3),
            )
            for position, row in enumerate(r for r in ordered if start < r < end):
                amount = number_at(row, column)
                if amount is None or amount.number is None:
                    continue
                label = labels[row].text
                bridge.adjustments.append(
                    AdjustmentDraft(
                        id=str(uuid4()),
                        position=position,
                        label=label,
                        item_key=item_key(label),
                        reported_amount=amount.number,
                        raw_text=amount.text[:128],
                        scale=scale,
                        value=amount.number * SCALE_FACTOR[scale] if scale else None,
                        currency=currency,
                        period_label=period,
                        fiscal_year=_fiscal_year(period),
                        category=categorize(label),
                        locator=amount.locator.model_dump(),
                        method=table.method,
                        confidence=round(amount.confidence, 3),
                    )
                )
            if bridge.adjustments:
                bridges.append(bridge)
    return bridges


__all__ = [
    "CATEGORIES",
    "CATEGORY_LABELS",
    "SCRUTINY",
    "AdjustmentDraft",
    "BridgeDraft",
    "build_bridges",
    "categorize",
    "item_key",
]
