"""Multimodal MVP scope: PowerPoint text, tables and native charts; native Excel charts; bar
charts drawn in PDFs. Chart values come only from the file's data or printed labels."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from tests.e2e.pdf_builder import Page, build_pdf
from tests.unit.test_documents_v2 import _register
from tests.unit.test_evidence_layer import _facts, _one, client  # noqa: F401 - fixture

from pe_analyst.document_intelligence.charts import pdf_charts
from pe_analyst.document_intelligence.processors import (
    PdfProcessor,
    PptxProcessor,
    XlsxProcessor,
    processor_for,
)
from pe_analyst.evidence.builder import build_facts


def _deck() -> bytes:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Financial performance ($ in millions)"
    data = CategoryChartData()
    data.categories = ["FY2022", "FY2023", "FY2024"]
    data.add_series("Revenue", (840, 905, 1000))
    data.add_series("EBITDA", (170, 196, 220))
    data.add_series("Headcount", (410, 430, 455))  # not a metric: kept in the chart only
    slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.5), Inches(6), Inches(4), data
    )
    second = deck.slides.add_slide(deck.slide_layouts[5])
    second.shapes.title.text = "Profitability ($ in millions)"
    table = second.shapes.add_table(3, 3, Inches(1), Inches(1.5), Inches(6), Inches(2)).table
    for r, row in enumerate([["", "FY2023", "FY2024"], ["Gross profit", "362", "400"],
                             ["Net income", "80", "100"]]):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    second.notes_slide.notes_text_frame.text = "Margins exclude the Leeds restructuring."
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def test_a_presentation_is_read_slide_by_slide(tmp_path: Path) -> None:
    path = tmp_path / "deck.pptx"
    path.write_bytes(_deck())
    output = PptxProcessor().process(path, "deck.pptx", "d1")
    document = output.extraction

    assert document.format == "pptx" and document.page_count == 2
    [chart] = document.charts
    assert chart.kind == "column" and chart.values_from == "embedded_data"
    assert chart.categories == ["FY2022", "FY2023", "FY2024"]
    assert [s.name for s in chart.series] == ["Revenue", "EBITDA", "Headcount"]
    assert chart.locator.kind == "slide" and chart.locator.slide == 1  # type: ignore[union-attr]
    notes = [b for b in document.text_blocks if b.locator.shape == "notes"]  # type: ignore[union-attr]
    assert notes and "Leeds" in notes[0].text
    assert "Page numbers in this report are slide numbers." in output.result.warnings

    facts = build_facts(document, "management_presentation").facts
    by_key = {(f.metric, f.period_label): f for f in facts}
    revenue = by_key[("revenue", "FY2024")]
    assert (revenue.reported_value, revenue.scale, revenue.value) == (1000, "millions", 1e9)
    assert revenue.method == "pptx_chart" and revenue.locator["slide"] == 1
    assert by_key[("ebitda", "FY2022")].reported_value == 170
    gross = by_key[("gross_profit", "FY2024")]
    assert gross.method == "pptx_table" and gross.locator["slide"] == 2
    assert not any(f.raw_label == "Headcount" for f in facts)


def test_presentations_upload_and_become_facts(client: TestClient) -> None:  # noqa: F811
    alice = _register(client, "alice")
    deal = client.post("/api/v1/deal-rooms", json={"name": "Deck"},
                       headers=alice.headers).json()["id"]
    response = client.post(
        "/api/v1/documents",
        files={"file": ("Management presentation.pptx", _deck(), "application/octet-stream")},
        data={"deal_room_id": deal},
        headers=alice.headers,
    )
    assert response.status_code == 202, response.text
    document = client.get(f"/api/v1/documents/{response.json()['document_id']}/status",
                          headers=alice.headers).json()
    assert document["status"] == "processed", document
    facts = _facts(client, alice, deal)
    revenue = _one(facts, metric="revenue", period_label="FY2023")
    assert revenue["method"] == "pptx_chart" and revenue["value"] == 905e6
    assert revenue["locator"]["kind"] == "slide"


def test_a_renamed_file_is_not_read_as_a_presentation() -> None:
    assert processor_for("deck.pptx", b"%PDF-1.4") is None
    assert processor_for("deck.pptx", b"PK\x03\x04") is not None


def test_pdf_bar_charts_are_read_from_their_printed_values(tmp_path: Path) -> None:
    path = tmp_path / "charts.pdf"
    path.write_bytes(build_pdf([
        Page().text("Revenue ($ in millions)", size=12)
        .bar_chart(["FY2022", "FY2023", "FY2024"], [840, 905, 1000]),
        Page().text("Revenue ($ in millions)", size=12)
        .bar_chart(["FY2022", "FY2023", "FY2024"], [840, 905, 1000], labels=False),
    ]))
    charts = pdf_charts(path)
    [labelled], [unlabelled] = charts[1], charts[2]
    assert labelled.categories == ["FY2022", "FY2023", "FY2024"]
    assert labelled.series[0].values == [840, 905, 1000]
    assert labelled.values_from == "data_labels" and labelled.confidence == 0.8
    assert labelled.title == "Revenue ($ in millions)"
    # No printed values: the chart is recorded, its values are not measured off the drawing.
    assert unlabelled.values_from == "not_read"
    assert unlabelled.series[0].values == [None, None, None]

    output = PdfProcessor().process(path, "charts.pdf", "d1")
    assert any("print no values" in w for w in output.extraction.warnings)
    facts = build_facts(output.extraction, "cim").facts
    chart_facts = [f for f in facts if f.method == "pdf_chart"]
    assert sorted((f.period_label, f.reported_value) for f in chart_facts) == [
        ("FY2022", 840), ("FY2023", 905), ("FY2024", 1000),
    ]
    assert {f.confidence for f in chart_facts} == {0.8}
    assert chart_facts[0].locator["page"] == 1 and chart_facts[0].locator["bbox"]


def test_table_shading_is_not_mistaken_for_a_chart(tmp_path: Path) -> None:
    page = Page().text("Shaded header")
    for index in range(4):  # four equal-height boxes on one baseline
        page.commands.append(f"0.9 0.9 0.9 rg {60 + index * 90} 600 80 18 re f")
    path = tmp_path / "shading.pdf"
    path.write_bytes(build_pdf([page]))
    assert pdf_charts(path) == {}


def _chart_workbook() -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    sheet["A1"] = "($ in thousands)"
    sheet.append(["", "FY2023", "FY2024"])
    sheet.append(["Revenue", 905_000, 1_000_000])
    data = book.create_sheet("Chart data")
    data.append(["Period", "Order intake"])
    data.append(["FY2023", 920_000])
    data.append(["FY2024", 1_030_000])
    chart = BarChart()
    chart.title = "Revenue"
    chart.add_data(Reference(sheet, min_col=2, max_col=3, min_row=3, max_row=3), from_rows=True,
                   titles_from_data=False)
    chart.set_categories(Reference(sheet, min_col=2, max_col=3, min_row=2, max_row=2))
    sheet.add_chart(chart, "E2")
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_excel_charts_are_read_from_the_cells_they_plot(tmp_path: Path) -> None:
    path = tmp_path / "book.xlsx"
    path.write_bytes(_chart_workbook())
    document = XlsxProcessor().process(path, "book.xlsx", "d1").extraction

    [chart] = document.charts
    assert chart.method == "xlsx_chart" and chart.title == "Revenue"
    assert chart.categories == ["FY2023", "FY2024"]
    assert chart.series[0].values == [905_000, 1_000_000]
    assert chart.series[0].source_ref == "'Summary'!$B$3:$C$3"
    assert chart.locator.model_dump() == {"kind": "sheet_range", "sheet": "Summary",
                                          "range": "B3:C3"}
    # The chart repeats cells already read, so it adds no second copy of the facts.
    facts: list[Any] = build_facts(document, "financial_model").facts
    assert sorted(f.method for f in facts if f.metric == "revenue") == ["xlsx_cell", "xlsx_cell"]
