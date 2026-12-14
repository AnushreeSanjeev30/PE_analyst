"""Turns a document's extraction (``ProcessedDocument``) into canonical financial facts.

Pure and deterministic: the same extraction always yields the same facts. For each table:

* **Periods** come from the column headers (spreadsheets and OCR record them; for text-layer
  PDF tables they are read here from the first rows). A table with one value column and no
  period headers takes the single fiscal year its page or sheet heading names
  ("Adjusted EBITDA reconciliation FY2024"); with no such heading it yields no facts.
* **Units** come from the nearest stated unit on the same page or sheet ("($ in thousands)").
  With none, ``scale`` and ``value`` stay NULL: the figure keeps its as-written number and is
  never given a unit.
* **Basis** is what the header states ("2025E" = projected). Audited accounts and annual
  reports report actuals, so their unlabelled fiscal years are ``actual`` with
  ``basis_source = "document_type"``, which keeps the inference visible.
* **Rows** whose label is a known metric (``evidence.metrics``) become facts; others stay in
  the extraction only. Cells with no number (a formula never calculated) yield no fact.
  Cells in hidden rows or sheets are kept, at half confidence.
* **Charts** with period categories become facts too, when the series (or, for a one-series
  chart, its title) names a known metric: "Revenue ($m)" over FY2022-FY2024. Values come only
  from the chart's data or its printed labels (``document_intelligence.charts``); a figure
  already read from a table or cell is not repeated.
* **Calculated facts**: EBITDA (operating income + D&A) and gross profit (revenue - cost of
  sales), only when the document does not report them itself, with links to their inputs.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from pe_analyst.document_intelligence.charts import chart_point_cells
from pe_analyst.document_intelligence.extraction import (
    Cell,
    Chart,
    ColumnHeader,
    ProcessedDocument,
    Table,
    UnitHint,
)
from pe_analyst.document_intelligence.structure import detect_period, detect_units

from .metrics import EXPENSE_METRICS, metric_for

SCALE_FACTOR = {"ones": 1.0, "thousands": 1e3, "millions": 1e6, "billions": 1e9}
ACTUAL_DOCUMENT_TYPES = frozenset({"audited_financials", "annual_report"})
HIDDEN_CONFIDENCE_FACTOR = 0.5
_FY_IN_TEXT = re.compile(r"\bFY\s*'?(\d{4}|\d{2})\b", re.I)


@dataclass(slots=True)
class FactDraft:
    id: str
    metric: str
    raw_label: str
    reported_value: float
    raw_text: str
    scale: str | None
    value: float | None
    currency: str | None
    period_label: str
    period_type: str
    fiscal_year: int | None
    basis: str | None
    basis_source: str | None
    locator: dict[str, Any]
    table_id: str | None
    method: str
    classification: str
    confidence: float
    derived_from: list[str] | None = None
    formula: str | None = None


@dataclass(slots=True)
class BuildResult:
    facts: list[FactDraft] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Context: where a table is, and what its page or sheet says
# ---------------------------------------------------------------------------


def _place(locator: Any) -> tuple[str, Any]:
    """A table's container: ("page", n), ("frame", n) or ("sheet", name)."""

    if locator.kind == "pdf_page":
        return ("page", locator.page)
    if locator.kind == "image_region":
        return ("frame", locator.frame)
    if locator.kind == "slide":
        return ("slide", locator.slide)
    return ("sheet", locator.sheet)


def _first_row(range_ref: str) -> int:
    match = re.search(r"(\d+)", range_ref)
    return int(match.group(1)) if match else 0


def _last_row(range_ref: str) -> int:
    numbers = re.findall(r"(\d+)", range_ref)
    return int(numbers[-1]) if numbers else 0


def _unit_for(table: Table, document: ProcessedDocument) -> UnitHint | None:
    """The stated unit nearest above (or inside) the table, on its page or sheet."""

    return _unit_near(table.locator, document)


def _unit_near(locator: Any, document: ProcessedDocument) -> UnitHint | None:
    place = _place(locator)
    hints = [hint for hint in _all_unit_hints(document) if _place(hint.locator) == place]
    stated = [hint for hint in hints if "number format" not in hint.text and hint.scale]
    if not stated:
        return None
    if place[0] != "sheet":
        return stated[0]
    table_end = _last_row(locator.range)
    above = [h for h in stated if _first_row(h.locator.range) <= table_end]  # type: ignore[union-attr]
    if not above:
        return None
    return max(above, key=lambda hint: _first_row(hint.locator.range))  # type: ignore[union-attr]


def _all_unit_hints(document: ProcessedDocument) -> list[UnitHint]:
    """Spreadsheets record their unit hints; for PDFs and images they are read here from the
    page text, line by line."""

    if document.unit_hints:
        return list(document.unit_hints)
    hints = []
    for block in document.text_blocks:
        for line in block.text.splitlines():
            stated = detect_units(line)
            if stated:
                hints.append(
                    UnitHint(
                        text=line.strip(),
                        scale=stated.scale,
                        currency=stated.currency,
                        locator=block.locator,
                    )
                )
    return hints


def _context_year(table: Table, document: ProcessedDocument) -> int | None:
    """The single fiscal year the table's page or sheet heading names, if exactly one."""

    place = _place(table.locator)
    years: set[int] = set()
    texts = [b.text for b in document.text_blocks if _place(b.locator) == place]
    if table.title:
        texts.append(table.title)
    for text in texts:
        for match in _FY_IN_TEXT.finditer(text):
            token = match.group(1)
            years.add(int(token) + (2000 if len(token) == 2 else 0))
    return years.pop() if len(years) == 1 else None


def _headers(table: Table) -> tuple[list[ColumnHeader], int | None]:
    """The table's period headers, and the row they sit on (None when recorded upstream)."""

    if table.headers:
        return list(table.headers), None
    rows: dict[int, list[Cell]] = defaultdict(list)
    for cell in table.cells:
        rows[cell.row].append(cell)
    for row in sorted(rows)[:3]:
        hints = {cell.column: detect_period(cell.text) for cell in rows[row]}
        if sum(hint is not None for hint in hints.values()) >= 2:
            headers = [
                ColumnHeader(
                    column=column,
                    text=next(c.text for c in rows[row] if c.column == column),
                    period_label=hint.label,
                    period_type=hint.period_type,
                    basis_hint=hint.basis,
                )
                for column, hint in hints.items()
                if hint is not None
            ]
            return headers, row
    return [], None


def _fiscal_year(label: str) -> int | None:
    match = re.search(r"(\d{4})", label)
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def build_facts(document: ProcessedDocument, document_type: str | None) -> BuildResult:
    result = BuildResult()
    seen: set[tuple[str, str, float]] = set()
    unitless_tables = 0

    for table in document.tables:
        headers, header_row = _headers(table)
        columns = {h.column: h for h in headers if h.period_label}
        rows: dict[int, list[Cell]] = defaultdict(list)
        for cell in table.cells:
            rows[cell.row].append(cell)

        if not columns:
            year = _context_year(table, document)
            value_columns = {c.column for c in table.cells if c.column > 0 and c.number is not None}
            if year is None or len(value_columns) != 1:
                continue
            columns = {
                value_columns.pop(): ColumnHeader(
                    column=0, text=f"FY{year}", period_label=f"FY{year}", period_type="FY"
                )
            }

        unit = _unit_for(table, document)
        if unit is None:
            unitless_tables += 1
        scale = unit.scale if unit else None
        currency = unit.currency if unit else None

        for row, cells in rows.items():
            if row == header_row:
                continue
            label_cell = next((c for c in cells if c.column == 0 and c.number is None), None)
            if label_cell is None:
                continue
            metric = metric_for(label_cell.text)
            if metric is None:
                continue
            for cell in cells:
                header = columns.get(cell.column)
                if header is None or cell.number is None or not header.period_label:
                    continue
                key = (metric, header.period_label, cell.number)
                if key in seen:
                    continue  # the same figure repeated elsewhere in the document
                seen.add(key)
                basis, basis_source = header.basis_hint, "header" if header.basis_hint else None
                if (
                    basis is None
                    and document_type in ACTUAL_DOCUMENT_TYPES
                    and header.period_type == "FY"
                ):
                    basis, basis_source = "actual", "document_type"
                magnitude = abs(cell.number) if metric in EXPENSE_METRICS else cell.number
                confidence = cell.confidence * (HIDDEN_CONFIDENCE_FACTOR if cell.hidden else 1.0)
                result.facts.append(
                    FactDraft(
                        id=str(uuid4()),
                        metric=metric,
                        raw_label=label_cell.text,
                        reported_value=cell.number,
                        raw_text=cell.text[:128],
                        scale=scale,
                        value=magnitude * SCALE_FACTOR[scale] if scale else None,
                        currency=currency,
                        period_label=header.period_label,
                        period_type=header.period_type or "FY",
                        fiscal_year=_fiscal_year(header.period_label),
                        basis=basis,
                        basis_source=basis_source,
                        locator=cell.locator.model_dump(),
                        table_id=table.id,
                        method=table.method,
                        classification="reported",
                        confidence=round(confidence, 3),
                    )
                )

    for chart in document.charts:
        result.facts.extend(_chart_facts(chart, document, document_type, seen))

    result.facts.extend(_derive(result.facts))
    if unitless_tables:
        result.notes.append(
            f"{unitless_tables} tables state no unit; their figures keep their as-written "
            "numbers and no normalized value until a unit is confirmed."
        )
    return result


_UNIT_SUFFIX = re.compile(
    r"\s*[(\[][^()\[\]]*[)\]]\s*$|\s*[-,:]\s*[$€£]?\s*(?:m|mn|k|bn|000s?)\s*$", re.I
)


def _metric_of_title(title: str | None) -> str | None:
    """A chart title as a metric: "Revenue ($m)" -> revenue. The whole title must name it."""

    if not title:
        return None
    return metric_for(title) or metric_for(_UNIT_SUFFIX.sub("", title))


def _chart_facts(
    chart: Chart,
    document: ProcessedDocument,
    document_type: str | None,
    seen: set[tuple[str, str, float]],
) -> list[FactDraft]:
    if chart.values_from == "not_read" or not chart.categories:
        return []
    periods = [detect_period(category) for category in chart.categories]
    if not any(periods):
        return []
    stated = detect_units(chart.title) if chart.title else None
    unit = stated or _unit_near(chart.locator, document)
    scale = unit.scale if unit else None
    currency = unit.currency if unit else None
    title_metric = _metric_of_title(chart.title)
    facts: list[FactDraft] = []
    for series in chart.series:
        metric = (metric_for(series.name) if series.name else None) or (
            title_metric if len(chart.series) == 1 else None
        )
        if metric is None:
            continue
        cells = chart_point_cells(series)
        for index, (period, number) in enumerate(zip(periods, series.values, strict=False)):
            if period is None or number is None:
                continue
            key = (metric, period.label, number)
            if key in seen:
                continue
            seen.add(key)
            basis, basis_source = period.basis, "header" if period.basis else None
            if (
                basis is None
                and document_type in ACTUAL_DOCUMENT_TYPES
                and period.period_type == "FY"
            ):
                basis, basis_source = "actual", "document_type"
            magnitude = abs(number) if metric in EXPENSE_METRICS else number
            point = cells[index] if index < len(cells) else None
            locator = point if point is not None else chart.locator
            facts.append(
                FactDraft(
                    id=str(uuid4()),
                    metric=metric,
                    raw_label=series.name or chart.title or metric,
                    reported_value=number,
                    raw_text=f"{chart.categories[index]}: {number:g}",
                    scale=scale,
                    value=magnitude * SCALE_FACTOR[scale] if scale else None,
                    currency=currency,
                    period_label=period.label,
                    period_type=period.period_type or "FY",
                    fiscal_year=_fiscal_year(period.label),
                    basis=basis,
                    basis_source=basis_source,
                    locator=locator.model_dump(),
                    table_id=chart.id,
                    method=chart.method,
                    classification="reported",
                    confidence=chart.confidence,
                )
            )
    return facts


def _derive(facts: list[FactDraft]) -> list[FactDraft]:
    """EBITDA and gross profit where the document gives their parts but not the total."""

    by_period: dict[str, dict[str, FactDraft]] = defaultdict(dict)
    for fact in facts:
        by_period[fact.period_label].setdefault(fact.metric, fact)
    derived: list[FactDraft] = []
    for period, metrics in by_period.items():
        for target, (a, b), sign, formula in (
            ("ebitda", ("ebit", "depreciation_amortization"), 1.0, "EBIT + D&A"),
            ("gross_profit", ("revenue", "cost_of_goods_sold"), -1.0, "revenue - cost of sales"),
        ):
            if target in metrics or a not in metrics or b not in metrics:
                continue
            fa, fb = metrics[a], metrics[b]
            if fa.scale != fb.scale:
                continue  # never combine figures stated in different units
            b_value = abs(fb.reported_value) if b in EXPENSE_METRICS else fb.reported_value
            reported = fa.reported_value + sign * b_value
            derived.append(
                FactDraft(
                    id=str(uuid4()),
                    metric=target,
                    raw_label=f"{target.replace('_', ' ')} (calculated: {formula})",
                    reported_value=reported,
                    raw_text=f"{fa.raw_text} {'+' if sign > 0 else '-'} {fb.raw_text}",
                    scale=fa.scale,
                    value=reported * SCALE_FACTOR[fa.scale] if fa.scale else None,
                    currency=fa.currency or fb.currency,
                    period_label=period,
                    period_type=fa.period_type,
                    fiscal_year=fa.fiscal_year,
                    basis=fa.basis,
                    basis_source=fa.basis_source,
                    locator=fa.locator,
                    table_id=fa.table_id,
                    method=fa.method,
                    classification="calculated",
                    confidence=round(min(fa.confidence, fb.confidence), 3),
                    derived_from=[fa.id, fb.id],
                    formula=formula,
                )
            )
    return derived


__all__ = ["SCALE_FACTOR", "BuildResult", "FactDraft", "build_facts"]
