"""OCR for scans and images: the layout geometry (always tested), and real Tesseract runs on a
rendered statement image and a scanned PDF (skipped where Tesseract is not installed; CI and
the Docker image have it)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pe_analyst.document_intelligence import ocr, processors
from pe_analyst.document_intelligence.extraction import PdfPageLocator
from pe_analyst.document_intelligence.ocr import OcrWord, layout_page, tesseract_available
from pe_analyst.document_intelligence.processors import (
    ImageProcessor,
    PdfProcessor,
    ProcessingError,
)

needs_tesseract = pytest.mark.skipif(
    not tesseract_available(), reason="Tesseract is not installed on this machine"
)


def _row(y: float, items: list[tuple[str, float]], confidence: float = 95.0) -> list[OcrWord]:
    """Words of one printed line; each item is (text, right edge in px)."""

    return [
        OcrWord(text, confidence, right - len(text) * 16, y, len(text) * 16, 30)
        for text, right in items
    ]


def _statement_words() -> list[OcrWord]:
    return [
        *_row(100, [("ABC", 120), ("Manufacturing", 360), ("Ltd", 420)]),
        *_row(150, [("Statement", 220), ("of", 260), ("profit", 380), ("or", 420), ("loss", 500)]),
        *_row(250, [("FY2023", 900), ("FY2024", 1200)]),
        *_row(300, [("Revenue", 200), ("22,000", 900), ("25,000", 1200)]),
        *_row(350, [("Cost", 120), ("of", 160), ("sales", 260), ("(12,000)", 905),
                    ("(13,500)", 1198)], confidence=55),
        *_row(400, [("Gross", 140), ("profit", 260), ("10,000", 897), ("11,500", 1203)]),
    ]


def _pdf_locate(dpi: int = 300, page: int = 1):  # type: ignore[no-untyped-def]
    return ocr._pdf_locator(dpi, page)


# ---------------------------------------------------------------------------
# Geometry (no Tesseract needed)
# ---------------------------------------------------------------------------


def test_words_become_paragraphs_and_a_table_with_period_headers() -> None:
    page = layout_page(_statement_words(), 1, _pdf_locate())

    assert [block.text for block in page.text_blocks] == [
        "ABC Manufacturing Ltd\nStatement of profit or loss"
    ]
    assert page.extracted_tables[0].rows == [
        [None, "FY2023", "FY2024"],
        ["Revenue", "22,000", "25,000"],
        ["Cost of sales", "(12,000)", "(13,500)"],
        ["Gross profit", "10,000", "11,500"],
    ]
    table = page.tables[0]
    assert [h.period_label for h in table.headers] == ["FY2023", "FY2024"]
    cost_2024 = next(c for c in table.cells if c.row == 2 and c.column == 2)
    assert cost_2024.number == -13500.0


def test_confidence_is_kept_per_cell_and_the_table_takes_the_lowest() -> None:
    page = layout_page(_statement_words(), 1, _pdf_locate())
    table = page.tables[0]

    doubtful = next(c for c in table.cells if c.text == "(12,000)")
    assert doubtful.confidence == 0.55
    assert table.confidence == 0.55
    assert page.low_confidence_words == 5  # the whole "Cost of sales" line
    assert 0.5 < page.mean_confidence < 1.0


def test_boxes_are_converted_from_render_pixels_to_pdf_points() -> None:
    page = layout_page(_statement_words(), 3, _pdf_locate(dpi=300, page=3))
    revenue = next(c for c in page.tables[0].cells if c.text == "Revenue")

    assert isinstance(revenue.locator, PdfPageLocator) and revenue.locator.page == 3
    box = revenue.locator.bbox
    assert box is not None and box.unit == "pt"
    # 300 dpi render: 72 / 300 points per pixel.
    assert box.x0 == pytest.approx((200 - 7 * 16) * 0.24) and box.y0 == pytest.approx(300 * 0.24)


def test_a_page_without_figures_has_no_tables() -> None:
    words = _row(100, [("Risk", 100), ("factors", 230)]) + _row(150, [("We", 60), ("may", 130)])

    page = layout_page(words, 1, _pdf_locate())

    assert page.tables == [] and page.text == "Risk factors\nWe may"


def test_an_empty_page() -> None:
    page = layout_page([], 1, _pdf_locate())

    assert (page.text, page.tables, page.word_count) == ("", [], 0)


# ---------------------------------------------------------------------------
# Without Tesseract
# ---------------------------------------------------------------------------


def test_an_image_upload_says_ocr_is_not_installed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(processors, "tesseract_available", lambda: False)
    path = tmp_path / "scan.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")

    with pytest.raises(ProcessingError, match="not installed"):
        ImageProcessor().process(path, "scan.png", "doc-1")


def test_a_scanned_pdf_page_is_reported_unread_without_ocr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pypdf import PdfWriter

    monkeypatch.setattr(processors, "tesseract_available", lambda: False)
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    path = tmp_path / "scan.pdf"
    with path.open("wb") as handle:
        writer.write(handle)

    output = PdfProcessor().process(path, "scan.pdf", "doc-1")

    assert any("OCR is not installed" in w for w in output.result.warnings)
    assert output.extraction.ocr is None


def test_ocr_confidence_replaces_the_fixed_text_confidence() -> None:
    from pe_analyst.document_intelligence.models import (
        DocumentIntelligenceResult,
        SectionKind,
        SourceReference,
        StatementLineItem,
    )

    page = layout_page(_statement_words(), 1, _pdf_locate())
    result = DocumentIntelligenceResult(
        statement_line_items=[
            StatementLineItem(
                SectionKind.INCOME_STATEMENT, "Revenue", ["22,000"],
                SourceReference(1, "Revenue 22,000", 0.85), [22000.0],
            ),
            StatementLineItem(
                SectionKind.INCOME_STATEMENT, "Revenue", ["9"],
                SourceReference(2, "Revenue 9", 0.85), [9.0],
            ),
        ]
    )

    processors._apply_ocr_confidence(result, {1: page})

    assert result.statement_line_items[0].source.confidence == 0.55  # lowest on the page
    assert result.statement_line_items[1].source.confidence == 0.85  # page 2 was not OCR'd


# ---------------------------------------------------------------------------
# Real Tesseract
# ---------------------------------------------------------------------------


def _statement_image(path: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (1700, 900), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=40)
    draw.text((80, 60), "ABC Manufacturing Ltd", font=font, fill=0)
    draw.text((80, 120), "Income statement ($ in thousands)", font=font, fill=0)
    lines = [
        ("", "FY2023", "FY2024"),
        ("Revenue", "22,000", "25,000"),
        ("Cost of sales", "(12,000)", "(13,500)"),
        ("Gross profit", "10,000", "11,500"),
        ("EBITDA", "5,200", "6,350"),
    ]
    for i, (label, a, b) in enumerate(lines):
        y = 260 + i * 90
        draw.text((80, y), label, font=font, fill=0)
        for text, right in ((a, 1150), (b, 1550)):
            width = draw.textlength(text, font=font)
            draw.text((right - width, y), text, font=font, fill=0)
    image.save(path)
    return path


@needs_tesseract
def test_a_photographed_statement_is_read_into_a_table(tmp_path: Path) -> None:
    path = _statement_image(tmp_path / "statement.png")

    output = ImageProcessor().process(path, "statement.png", "doc-1")

    extraction = output.extraction
    assert extraction.format == "image" and extraction.ocr is not None
    rows = {
        next((c.text for c in t.cells if c.row == r and c.column == 0), None): [
            c.number for c in sorted(t.cells, key=lambda c: c.column) if c.row == r and c.column
        ]
        for t in extraction.tables
        for r in range(t.n_rows)
    }
    assert rows["Revenue"] == [22000.0, 25000.0]
    assert rows["Cost of sales"] == [-12000.0, -13500.0]
    assert [h.period_label for h in extraction.tables[0].headers] == ["FY2023", "FY2024"]
    cell = next(c for t in extraction.tables for c in t.cells if c.text == "25,000")
    assert cell.locator.kind == "image_region" and cell.locator.bbox is not None
    assert 0 < cell.confidence <= 1


@needs_tesseract
def test_a_scanned_pdf_is_read_and_its_statement_lines_cite_the_page(tmp_path: Path) -> None:
    from PIL import Image

    image_path = _statement_image(tmp_path / "statement.png")
    pdf_path = tmp_path / "scanned_accounts.pdf"
    with Image.open(image_path) as image:
        image.convert("RGB").save(pdf_path, resolution=200)

    output = PdfProcessor().process(pdf_path, "scanned_accounts.pdf", "doc-2")

    assert output.extraction.ocr is not None and output.extraction.ocr.pages == [1]
    assert any("read by OCR" in w for w in output.result.warnings)
    revenue = next(i for i in output.result.statement_line_items if i.label == "Revenue")
    assert revenue.parsed_values[:2] == [22000.0, 25000.0]
    assert revenue.source.page_number == 1
    assert revenue.source.confidence <= output.extraction.tables[0].confidence + 1e-9
    box = output.extraction.tables[0].locator.bbox  # type: ignore[union-attr]
    assert box is not None and box.unit == "pt"
