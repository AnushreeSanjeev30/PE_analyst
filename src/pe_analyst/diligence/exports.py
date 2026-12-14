"""Deal exports (Phase 9): the diligence workbook, the screening report and the question list.

* **Workbook** (.xlsx): every fact with its source and review state, the discrepancies, the
  EBITDA bridge with live formulas (change a diligence amount and the totals follow), the red
  flags, the questions and the source documents. Amounts are stored in single currency units
  and *displayed* in the deal's scale by number format, so nothing is rounded.
* **Screening report** (PDF or Word): a short document for an investment committee: what was
  reviewed, the key figures and where they come from, the bridge, the flags, the open
  disagreements and the main questions.
* **Management questions** (Word or PDF): the question list to send, grouped by topic, each
  with its references.

Everything is read from the stored evidence and the analyst's decisions; nothing is
recalculated or estimated here beyond sums shown with their parts.
"""

from __future__ import annotations

import io
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from pe_analyst.db.models import ManagementQuestionModel
from pe_analyst.deals.export import Bullets, ExportDocument, Heading, Paragraph, Table
from pe_analyst.document_intelligence.schemas import display_name
from pe_analyst.evidence.bridge import PeriodBridge, authoritative
from pe_analyst.evidence.metrics import label_for

from .context import DealContext
from .flags import RedFlag
from .formatting import money, percent
from .questions import _locator_text

KEY_METRICS = (
    "revenue",
    "gross_profit",
    "ebitda",
    "adjusted_ebitda",
    "net_income",
    "operating_cash_flow",
    "capital_expenditure",
    "total_debt",
    "long_term_debt",
)
DISCLAIMER = (
    "Prepared with PE Deal Intelligence. Figures are extracted from the documents listed, with "
    "their locations, and reviewed by the deal team where marked. Totals are sums of the figures "
    "shown. Management adjustments are management's; the diligence view is the deal team's. "
    "Check against the source documents before relying on any figure. Decision support, not "
    "investment advice."
)
_SCALE_FORMATS = {
    "billions": '#,##0.0,,,;(#,##0.0,,,);"-"',
    "millions": '#,##0.0,,;(#,##0.0,,);"-"',
    "thousands": '#,##0,;(#,##0,);"-"',
    "ones": '#,##0;(#,##0);"-"',
}


def _now() -> datetime:
    return datetime.now(UTC)


def display_scale(context: DealContext) -> str:
    """The scale most of the deal's figures are stated in."""

    scales = Counter(v.fact.scale for v in context.views if v.fact.scale)
    if not scales:
        return "ones"
    # Prefer the coarsest common scale for readability when there is a tie.
    order = {"billions": 0, "millions": 1, "thousands": 2, "ones": 3}
    return min(scales, key=lambda s: (-scales[s], order[s]))


def currency_of(context: DealContext) -> str | None:
    return next((v.fact.currency for v in context.views if v.fact.currency), None)


def key_figures(context: DealContext) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Fiscal years and, per metric, the authoritative figure for each year."""

    discrepancies = context.visible_discrepancies()
    periods = sorted(
        {
            v.fact.period_label
            for v in context.views
            if v.fact.period_type == "FY" and v.fact.period_label
        },
        key=lambda p: (len(p), p),
    )
    table: dict[str, dict[str, Any]] = {}
    for metric in KEY_METRICS:
        row: dict[str, Any] = {}
        for period in periods:
            found = authoritative(context.views, metric, period, discrepancies)
            if found:
                row[period] = found[0]
        if row:
            table[metric] = row
    return periods, table


# ---------------------------------------------------------------------------
# Workbook
# ---------------------------------------------------------------------------


def build_workbook(
    context: DealContext, flags: list[RedFlag], questions: list[ManagementQuestionModel]
) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    scale = display_scale(context)
    currency = currency_of(context)
    amount_format = _SCALE_FORMATS[scale]
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="7A1F2B")
    total_font = Font(bold=True)
    note_font = Font(italic=True, color="666666")
    wrap = Alignment(wrap_text=True, vertical="top")

    book = Workbook()

    def header(sheet: Any, row: int, titles: list[str], widths: list[int] | None = None) -> None:
        for column, title in enumerate(titles, start=1):
            cell = sheet.cell(row=row, column=column, value=title)
            cell.font, cell.fill = header_font, header_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for column, width in enumerate(widths or [], start=1):
            sheet.column_dimensions[get_column_letter(column)].width = width

    unit_note = f"Amounts are stored in single {currency or 'currency'} units and shown in {scale}."

    # Summary -----------------------------------------------------------------
    summary = book.active
    summary.title = "Summary"
    summary["A1"] = f"{context.deal.name}: diligence workbook"
    summary["A1"].font = Font(bold=True, size=14)
    company = getattr(context.deal, "company_name", None)
    summary["A2"] = " · ".join(
        x
        for x in [
            company,
            getattr(context.deal, "sector", None),
            f"generated {_now():%d %b %Y %H:%M} UTC",
        ]
        if x
    )
    summary["A3"] = unit_note
    summary["A3"].font = note_font
    periods, figures = key_figures(context)
    header(
        summary, 5, ["Key figures", *periods, "Source of latest"], [34] + [14] * len(periods) + [44]
    )
    row = 6
    for metric, by_period in figures.items():
        summary.cell(row=row, column=1, value=label_for(metric))
        for index, period in enumerate(periods, start=2):
            view = by_period.get(period)
            if view is not None:
                cell = summary.cell(row=row, column=index, value=view.current_value)
                cell.number_format = amount_format
                if view.fact.basis in ("projected", "budget"):
                    cell.font = Font(italic=True)
        latest = by_period[max(by_period, key=lambda p: (len(p), p))]
        summary.cell(
            row=row,
            column=len(periods) + 2,
            value=f"{display_name(latest.document.file_name)} "
            f"({_locator_text(latest.fact.locator)})",
        )
        row += 1
    row += 1
    summary.cell(
        row=row, column=1, value="Italic figures are projections or budgets."
    ).font = note_font
    row += 2
    counts = [
        ("Documents", len(context.documents)),
        ("Facts extracted", len(context.views)),
        ("Facts reviewed", sum(v.status != "pending" for v in context.views)),
        ("Open discrepancies", sum(d.status == "open" for d in context.visible_discrepancies())),
        ("Red flags (not dismissed)", sum(f.status != "dismissed" for f in flags)),
        ("Questions for management", sum(q.status != "dismissed" for q in questions)),
    ]
    for label, count in counts:
        summary.cell(row=row, column=1, value=label)
        summary.cell(row=row, column=2, value=count)
        row += 1

    # Bridge ------------------------------------------------------------------
    bridge = book.create_sheet("EBITDA bridge")
    bridge["A1"] = "EBITDA bridge: management's adjustments and the diligence view"
    bridge["A1"].font = Font(bold=True, size=13)
    bridge["A2"] = (
        unit_note + " Edit column F (diligence amount) and the totals follow. Pending items "
        "are not in the diligence total."
    )
    bridge["A2"].font = note_font
    row = 4
    for period_bridge in context.bridge.periods:
        row = _bridge_block(bridge, row, period_bridge, header, amount_format, total_font, wrap)
    if not context.bridge.periods:
        bridge.cell(
            row=row,
            column=1,
            value="No management EBITDA bridge was found in the deal's documents.",
        )

    # Facts -------------------------------------------------------------------
    facts = book.create_sheet("Facts")
    header(
        facts,
        1,
        [
            "Metric",
            "Period",
            "Basis",
            "Document",
            "Location",
            "As written",
            "Scale",
            "Value",
            "Status",
            "Current value",
            "Classification",
            "Method",
            "Confidence",
            "Review note",
        ],
        [26, 10, 10, 36, 14, 14, 10, 16, 11, 16, 16, 11, 11, 40],
    )
    for index, view in enumerate(
        sorted(
            context.views,
            key=lambda v: (
                v.fact.metric,
                v.fact.period_label or "",
                display_name(v.document.file_name),
            ),
        ),
        start=2,
    ):
        fact = view.fact
        values = [
            label_for(fact.metric),
            fact.period_label,
            fact.basis,
            display_name(view.document.file_name),
            _locator_text(fact.locator),
            fact.reported_value,
            fact.scale,
            fact.value,
            view.status,
            view.current_value,
            view.classification,
            fact.method,
            fact.confidence,
            view.latest_review.reason if view.latest_review else None,
        ]
        for column, value in enumerate(values, start=1):
            cell = facts.cell(row=index, column=column, value=value)
            if column in (8, 10):
                cell.number_format = amount_format
    facts.freeze_panes = "A2"
    facts.auto_filter.ref = f"A1:N{max(len(context.views) + 1, 2)}"

    # Discrepancies -----------------------------------------------------------
    disc = book.create_sheet("Discrepancies")
    header(
        disc,
        1,
        [
            "Metric",
            "Period",
            "Document A",
            "Value A",
            "Document B",
            "Value B",
            "Difference",
            "Difference %",
            "Possible reasons",
            "Status",
            "Resolution",
            "Note",
        ],
        [24, 10, 34, 14, 34, 14, 14, 12, 60, 10, 14, 40],
    )
    views = {v.fact.id: v for v in context.views}
    for index, record in enumerate(context.visible_discrepancies(), start=2):
        a, b = views[record.fact_a_id], views[record.fact_b_id]
        values = [
            label_for(record.metric),
            record.period_label,
            f"{display_name(a.document.file_name)} ({_locator_text(a.fact.locator)})",
            record.value_a,
            f"{display_name(b.document.file_name)} ({_locator_text(b.fact.locator)})",
            record.value_b,
            f"=F{index}-D{index}",
            f'=IF(D{index}=0,"",G{index}/ABS(D{index}))',
            " ".join(r["text"] for r in record.reasons),
            record.status,
            record.resolution,
            record.resolution_note,
        ]
        for column, value in enumerate(values, start=1):
            cell = disc.cell(row=index, column=column, value=value)
            if column in (4, 6, 7):
                cell.number_format = amount_format
            if column == 8:
                cell.number_format = "0.0%"
            if column == 9:
                cell.alignment = wrap
    disc.freeze_panes = "A2"

    # Red flags ---------------------------------------------------------------
    red = book.create_sheet("Red flags")
    header(
        red,
        1,
        ["Severity", "Category", "Period", "Flag", "Detail", "Rule", "Evidence", "Status", "Note"],
        [10, 18, 10, 44, 70, 44, 50, 11, 36],
    )
    for index, flag in enumerate(flags, start=2):
        evidence = "; ".join(
            f"{e.document_name} ({_locator_text(e.locator)})" for e in flag.evidence
        )
        values = [
            flag.severity,
            flag.category.replace("_", " "),
            flag.period_label,
            flag.title,
            flag.detail,
            flag.rule,
            evidence,
            flag.status,
            flag.review_note,
        ]
        for column, value in enumerate(values, start=1):
            red.cell(row=index, column=column, value=value).alignment = wrap
    red.freeze_panes = "A2"

    # Questions ---------------------------------------------------------------
    qs = book.create_sheet("Questions")
    header(
        qs,
        1,
        ["#", "Priority", "Topic", "Question", "References", "Status", "Answer"],
        [5, 10, 14, 90, 50, 11, 60],
    )
    live = [q for q in questions if q.status != "dismissed"]
    for index, question in enumerate(live, start=2):
        refs = "; ".join(
            f"{e.get('document_name')} ({_locator_text(e.get('locator') or {})})"
            for e in question.evidence
        )
        values = [
            index - 1,
            question.priority,
            question.topic,
            question.text,
            refs,
            question.status,
            question.answer,
        ]
        for column, value in enumerate(values, start=1):
            qs.cell(row=index, column=column, value=value).alignment = wrap
    qs.freeze_panes = "A2"

    # Sources -----------------------------------------------------------------
    sources = book.create_sheet("Sources")
    header(
        sources,
        1,
        ["Document", "Type", "Version", "Pages / sheets", "Processed", "SHA-256"],
        [44, 26, 9, 14, 20, 66],
    )
    for index, document in enumerate(context.documents, start=2):
        values = [
            display_name(document.file_name),
            (document.document_type or "").replace("_", " "),
            document.version,
            document.page_count,
            document.processed_at.strftime("%Y-%m-%d %H:%M") if document.processed_at else None,
            document.sha256,
        ]
        for column, value in enumerate(values, start=1):
            sources.cell(row=index, column=column, value=value)

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _bridge_block(
    sheet: Any,
    row: int,
    period: PeriodBridge,
    header: Any,
    amount_format: str,
    total_font: Any,
    wrap: Any,
) -> int:
    from openpyxl.styles import Font

    sheet.cell(row=row, column=1, value=f"{period.period_label}").font = Font(bold=True, size=12)
    row += 1
    header(
        sheet,
        row,
        [
            "Line",
            "Category",
            "Scrutiny",
            "Management amount",
            "State",
            "Diligence amount",
            "Note",
            "Source",
        ],
        [46, 30, 10, 18, 11, 18, 44, 44],
    )
    row += 1
    base_row = row
    sheet.cell(row=row, column=1, value="Reported EBITDA (base)").font = total_font
    if period.base:
        for column in (4, 6):
            cell = sheet.cell(row=row, column=column, value=period.base.value)
            cell.number_format = amount_format
        sheet.cell(row=row, column=7, value=period.base.reason).alignment = wrap
        if period.base.source:
            sheet.cell(
                row=row,
                column=8,
                value=f"{period.base.source.document_name} "
                f"({_locator_text(period.base.source.locator)})",
            )
    row += 1
    first = row
    for item in period.items:
        source = item.sources[0] if item.sources else None
        values: list[Any] = [
            item.label + (" (analyst)" if item.origin == "analyst" else ""),
            item.category_label,
            item.scrutiny,
            item.management_amount,
            item.state,
            item.diligence_amount,
            item.note,
            f"{source.document_name} ({_locator_text(source.locator)})" if source else None,
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=row, column=column, value=value)
            if column in (4, 6):
                cell.number_format = amount_format
            if column == 7:
                cell.alignment = wrap
        row += 1
    last = row - 1
    span = f"{first}:{last}" if last >= first else None

    def total(label: str, column: int, formula: str) -> None:
        nonlocal row
        sheet.cell(row=row, column=1, value=label).font = total_font
        cell = sheet.cell(row=row, column=column, value=formula)
        cell.number_format, cell.font = amount_format, total_font
        row += 1

    if span:
        d0, d1 = span.split(":")
        total("Management adjusted EBITDA (computed)", 4, f"=D{base_row}+SUM(D{d0}:D{d1})")
        total("Diligence adjusted EBITDA", 6, f"=F{base_row}+SUM(F{d0}:F{d1})")
        total(
            "Pending (not in the diligence total)", 4, f'=SUMIF(E{d0}:E{d1},"pending",D{d0}:D{d1})'
        )
    if period.management_adjusted is not None:
        sheet.cell(row=row, column=1, value="Management adjusted EBITDA (as stated)")
        cell = sheet.cell(row=row, column=4, value=period.management_adjusted)
        cell.number_format = amount_format
        row += 1
    for note in period.notes:
        sheet.cell(row=row, column=1, value=note).font = Font(italic=True, color="666666")
        row += 1
    return row + 1


# ---------------------------------------------------------------------------
# Screening report
# ---------------------------------------------------------------------------


def build_screening_report(
    context: DealContext, flags: list[RedFlag], questions: list[ManagementQuestionModel]
) -> ExportDocument:
    deal = context.deal
    scale = display_scale(context)
    currency = currency_of(context)
    company = getattr(deal, "company_name", None) or deal.name
    document = ExportDocument(
        title=f"Screening report: {deal.name}",
        subtitle=" · ".join(
            x for x in [company, getattr(deal, "sector", None), f"{_now():%d %B %Y}"] if x
        ),
        footer=DISCLAIMER,
    )
    blocks = document.blocks
    live_flags = [f for f in flags if f.status != "dismissed"]
    high = [f for f in live_flags if f.severity == "high"]
    open_disc = [d for d in context.visible_discrepancies() if d.status == "open"]
    reviewed = sum(v.status != "pending" for v in context.views)
    blocks.append(
        Paragraph(
            f"{len(context.documents)} documents reviewed; {len(context.views)} figures extracted, "
            f"{reviewed} confirmed or corrected by the deal team. {len(high)} high-severity red "
            f"flags, {len(open_disc)} unresolved disagreements between documents.",
            "lead",
        )
    )

    blocks.append(Heading("Key figures"))
    periods, figures = key_figures(context)
    if figures:
        rows = []
        for metric, by_period in figures.items():
            cells = []
            for period in periods:
                view = by_period.get(period)
                text = money(view.current_value, scale, currency) if view else ""
                if view and view.fact.basis in ("projected", "budget"):
                    text += " (P)"
                cells.append(text)
            rows.append([label_for(metric), *cells])
        blocks.append(Table(["", *periods], rows, [2.2] + [1] * len(periods)))
        blocks.append(
            Paragraph(
                "Each figure is the most authoritative one in the deal (audited accounts before "
                "management documents) unless the deal team resolved a disagreement otherwise. "
                "(P): projection or budget.",
                "note",
            )
        )
    else:
        blocks.append(Paragraph("No financial figures were extracted from the documents."))

    for pb in context.bridge.periods:
        blocks.append(Heading(f"EBITDA bridge, {pb.period_label}"))
        lines = [
            [
                "Reported EBITDA",
                money(pb.base.value if pb.base else None, scale, currency),
                "",
            ],
        ]
        for item in pb.items:
            lines.append(
                [
                    item.label + (" (analyst)" if item.origin == "analyst" else ""),
                    money(item.management_amount, scale, currency)
                    if item.origin == "management"
                    else "",
                    {"pending": "pending"}.get(
                        item.state,
                        money(item.diligence_amount, scale, currency) + f" ({item.state})",
                    ),
                ]
            )
        lines.append(
            ["Management adjusted EBITDA", money(pb.management_adjusted, scale, currency), ""]
        )
        lines.append(
            ["Diligence adjusted EBITDA", "", money(pb.diligence_adjusted, scale, currency)]
        )
        blocks.append(Table(["", "Management", "Diligence view"], lines, [3, 1.2, 1.6]))
        notes = []
        if pb.pending_count:
            notes.append(
                f"{pb.pending_count} adjustments "
                f"({money(pb.pending_total, scale, currency)}) "
                "are still pending review and are not in the diligence figure."
            )
        if pb.adjustments_pct_of_base is not None:
            notes.append(
                f"Management's adjustments are {percent(pb.adjustments_pct_of_base)} of "
                "reported EBITDA."
            )
        notes.extend(pb.notes)
        if notes:
            blocks.append(Paragraph(" ".join(notes), "note"))

    blocks.append(Heading("Red flags"))
    if live_flags:
        blocks.append(
            Table(
                ["Severity", "Flag", "Detail"],
                [[f.severity, f.title, f.detail] for f in live_flags[:20]],
                [0.8, 2.2, 4],
            )
        )
        dismissed = len(flags) - len(live_flags)
        if dismissed:
            blocks.append(Paragraph(f"{dismissed} flags were dismissed by the deal team.", "note"))
    else:
        blocks.append(Paragraph("No red flags."))

    blocks.append(Heading("Unresolved disagreements"))
    if open_disc:
        views = {v.fact.id: v for v in context.views}
        rows = []
        for record in open_disc:
            a, b = views[record.fact_a_id], views[record.fact_b_id]
            rows.append(
                [
                    f"{label_for(record.metric)} {record.period_label}",
                    f"{money(record.value_a, scale, currency)} "
                    f"({display_name(a.document.file_name)})",
                    f"{money(record.value_b, scale, currency)} "
                    f"({display_name(b.document.file_name)})",
                    percent(abs(record.pct_difference))
                    if record.pct_difference is not None
                    else "",
                ]
            )
        blocks.append(
            Table(["Figure", "Document A", "Document B", "Diff."], rows, [1.6, 2.4, 2.4, 0.7])
        )
    else:
        blocks.append(Paragraph("None: every compared figure agrees, or was resolved."))

    live_questions = [q for q in questions if q.status not in ("dismissed", "closed")]
    blocks.append(Heading("Main questions for management"))
    top = [q for q in live_questions if q.priority == "high"] or live_questions
    if top:
        blocks.append(Bullets([q.text for q in top[:12]]))
        if len(live_questions) > len(top[:12]):
            blocks.append(
                Paragraph(
                    f"{len(live_questions) - len(top[:12])} further questions are in the question "
                    "list.",
                    "note",
                )
            )
    else:
        blocks.append(Paragraph("No open questions."))

    blocks.append(Heading("Documents reviewed"))
    blocks.append(
        Table(
            ["Document", "Type", "Version"],
            [
                [
                    display_name(d.file_name),
                    (d.document_type or "").replace("_", " "),
                    str(d.version),
                ]
                for d in context.documents
            ],
            [3.5, 2, 0.7],
        )
    )
    blocks.append(Paragraph(DISCLAIMER, "note"))
    return document


def build_questions_document(
    context: DealContext, questions: list[ManagementQuestionModel]
) -> ExportDocument:
    deal = context.deal
    document = ExportDocument(
        title=f"Questions for management: {deal.name}",
        subtitle=f"{getattr(deal, 'company_name', None) or deal.name} · {_now():%d %B %Y}",
        footer="Each question refers to the documents received; references give the page, "
        "sheet or slide.",
    )
    live = [q for q in questions if q.status not in ("dismissed", "closed")]
    if not live:
        document.blocks.append(Paragraph("No open questions."))
        return document
    number = 0
    for topic in sorted({q.topic for q in live}):
        document.blocks.append(Heading(topic.capitalize()))
        for question in [q for q in live if q.topic == topic]:
            number += 1
            document.blocks.append(Paragraph(f"{number}. {question.text}"))
            refs = "; ".join(
                f"{e.get('document_name')}, {_locator_text(e.get('locator') or {})}"
                for e in question.evidence[:3]
            )
            if refs:
                document.blocks.append(Paragraph(f"References: {refs}", "note"))
    return document


__all__ = [
    "build_questions_document",
    "build_screening_report",
    "build_workbook",
    "display_scale",
    "key_figures",
]
