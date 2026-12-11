"""Phase 2 spreadsheet ingestion: XLSX, legacy XLS and CSV, and the structure hints shared with
OCR (periods, units, totals)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from tests.unit.spreadsheet_fixtures import deal_workbook, write

from pe_analyst.document_intelligence.extraction import Cell, ProcessedDocument, Table
from pe_analyst.document_intelligence.processors import ProcessingError, XlsxProcessor
from pe_analyst.document_intelligence.spreadsheet import read_csv, read_xls, read_xlsx
from pe_analyst.document_intelligence.structure import (
    detect_period,
    detect_units,
    parse_cell_number,
    periods_from_dates,
    units_from_number_format,
)


@pytest.fixture
def workbook(tmp_path: Path) -> ProcessedDocument:
    path = write(tmp_path, "Financials_2023_2025.xlsx", deal_workbook())
    return read_xlsx(path, "doc-1", path.name, "1.0").document


def _table(document: ProcessedDocument, sheet: str, title: str | None = None) -> Table:
    return next(
        t
        for t in document.tables
        if t.locator.kind == "sheet_range"
        and t.locator.sheet == sheet
        and (title is None or t.title == title)
    )


def _cell(table: Table, ref: str) -> Cell:
    return next(
        c for c in table.cells if c.locator.kind == "sheet_range" and c.locator.range == ref
    )


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


def test_formulas_and_saved_values_are_kept_apart(workbook: ProcessedDocument) -> None:
    pl = _table(workbook, "P&L")

    gross = _cell(pl, "C6")
    assert (gross.formula, gross.cached_value, gross.number) == ("=C4+C5", 11500, 11500.0)
    typed = _cell(pl, "C4")
    assert (typed.formula, typed.cached_value, typed.number) == (None, None, 25000.0)


def test_a_formula_saved_without_calculating_stays_unknown(workbook: ProcessedDocument) -> None:
    ebitda_2025 = _cell(_table(workbook, "P&L"), "D10")

    assert ebitda_2025.formula == "=D6+D9"
    assert ebitda_2025.cached_value is None and ebitda_2025.number is None  # not recalculated
    assert any("no saved result" in warning for warning in workbook.warnings)


def test_a_stale_sum_is_reported_not_trusted(workbook: ProcessedDocument) -> None:
    stale = [w for w in workbook.warnings if "differs from the sum" in w]

    assert len(stale) == 1
    assert stale[0].startswith("P&L!D9: the saved result -5000")
    assert "(-5400)" in stale[0]
    # The saved value is reported as saved, not silently corrected.
    assert _cell(_table(workbook, "P&L"), "D9").cached_value == -5000


def test_period_headers_keep_the_basis_the_file_states(workbook: ProcessedDocument) -> None:
    headers = _table(workbook, "P&L").headers

    assert [(h.period_label, h.basis_hint) for h in headers] == [
        ("FY2023", "actual"), ("FY2024", "actual"), ("FY2025", "projected"),
    ]


def test_date_headers_spaced_a_month_apart_are_months(workbook: ProcessedDocument) -> None:
    monthly = _table(workbook, "Monthly", title="Revenue by month")

    assert [h.period_label for h in monthly.headers] == ["2025-01", "2025-02", "2025-03"]
    assert {h.period_type for h in monthly.headers} == {"M"}


def test_units_are_recorded_including_display_scaling(workbook: ProcessedDocument) -> None:
    stated = [(h.scale, h.currency, h.locator.range) for h in workbook.unit_hints]  # type: ignore[union-attr]

    assert ("thousands", "$", "A2") in stated
    display = next(h for h in workbook.unit_hints if "number format" in h.text)
    assert display.scale == "thousands" and "stored values are unscaled" in display.text
    # Values themselves are never scaled.
    assert _cell(_table(workbook, "P&L"), "B4").number == 22000.0


def test_hidden_rows_and_sheets_are_read_and_flagged(workbook: ProcessedDocument) -> None:
    pl = _table(workbook, "P&L")

    assert _cell(pl, "B11").hidden and _cell(pl, "B11").number == 150.0
    workings = _table(workbook, "Old workings")
    assert all(cell.hidden for cell in workings.cells)
    assert next(s for s in workbook.sheets if s.name == "Old workings").hidden
    assert any("'Old workings' is hidden" in w for w in workbook.warnings)


def test_merged_cells_comments_notes_and_names_are_kept(workbook: ProcessedDocument) -> None:
    pl = _table(workbook, "P&L")

    assert pl.title == "ABC Manufacturing - Income Statement"
    assert _cell(pl, "A1").merged_range == "A1:D1"
    texts = {block.locator.range: block.text for block in workbook.text_blocks}  # type: ignore[union-attr]
    assert texts["C10"] == "Comment: Includes one-off legal costs of 400"
    assert texts["A13"].startswith("Note: FY2024 revenue was restated")
    assert [(n.name, n.destination) for n in workbook.named_ranges] == [
        ("Revenue_FY24", "'P&L'!$C$4")
    ]


def test_total_rows_and_separate_tables_are_found(workbook: ProcessedDocument) -> None:
    pl = _table(workbook, "P&L")
    customers = next(t for t in workbook.tables if t.locator.range == "A5:C9")  # type: ignore[union-attr]

    assert pl.total_rows == [8]  # "Total operating expenses" (=SUM)
    assert customers.total_rows == [4]
    assert pl.locator.range == "A1:D11"  # type: ignore[union-attr]


def test_a_corrupt_workbook_fails_cleanly(tmp_path: Path) -> None:
    path = write(tmp_path, "broken.xlsx", b"PK\x03\x04 not really a zip")

    with pytest.raises(ProcessingError, match="not a readable workbook"):
        XlsxProcessor().process(path, "broken.xlsx", "doc-1")


# ---------------------------------------------------------------------------
# Legacy XLS and CSV
# ---------------------------------------------------------------------------


def test_legacy_xls_keeps_values_and_says_formulas_are_unavailable(tmp_path: Path) -> None:
    import xlwt  # type: ignore[import-untyped]

    book = xlwt.Workbook()
    sheet = book.add_sheet("P&L")
    sheet.write(0, 0, "($ in millions)")
    for c, header in enumerate(["", "FY2024", "FY2025E"]):
        sheet.write(1, c, header)
    sheet.write(2, 0, "Revenue")
    sheet.write(2, 1, 25.0)
    sheet.write(2, 2, 27.5)
    sheet.write(3, 0, "Total revenue")
    sheet.write(3, 1, xlwt.Formula("SUM(B3:B3)"))
    hidden = book.add_sheet("Workings")
    hidden.write(0, 0, "x")
    hidden.write(0, 1, 1)
    hidden.visibility = 1
    path = tmp_path / "legacy.xls"
    book.save(str(path))

    document = read_xls(path, "doc-2", "legacy.xls", "1.0").document

    table = _table(document, "P&L")
    assert _cell(table, "C3").number == 27.5
    assert [h.basis_hint for h in table.headers] == [None, "projected"]
    assert table.total_rows == [3]  # row 0 is the "($ in millions)" line
    assert any(h.scale == "millions" for h in document.unit_hints)
    assert any("formulas cannot be read" in w for w in document.warnings)
    assert next(s for s in document.sheets if s.name == "Workings").hidden


def test_csv_with_semicolons_and_decimal_commas(tmp_path: Path) -> None:
    content = (
        "Kunde;Umsatz 2024;Umsatz 2025\n"
        "EUR in thousands;;\n"
        "Customer A;1.234,50;1.300,00\n"
        "Customer B;(250,75);300,25\n"
    ).encode("utf-8-sig")
    path = write(tmp_path, "customers.csv", content)

    document = read_csv(path, "doc-3", "customers.csv", "1.0").document

    table = document.tables[0]
    assert _cell(table, "B3").number == 1234.5
    assert _cell(table, "B4").number == -250.75
    assert any("decimal comma" in w for w in document.warnings)
    assert any(h.scale == "thousands" and h.currency == "EUR" for h in document.unit_hints)
    assert table.locator.sheet == "customers"  # type: ignore[union-attr]


def test_csv_with_commas_and_a_non_utf8_encoding(tmp_path: Path) -> None:
    content = 'Customer,FY2024\n"Société Générale","1,250"\n'.encode("cp1252")
    path = write(tmp_path, "accounts.csv", content)

    document = read_csv(path, "doc-4", "accounts.csv", "1.0").document

    table = document.tables[0]
    assert _cell(table, "A2").text == "Société Générale"
    assert _cell(table, "B2").number == 1250.0
    assert any("Windows-1252" in w for w in document.warnings)


# ---------------------------------------------------------------------------
# Structure hints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("FY2024", ("FY2024", "FY", None)),
        ("FY'24", ("FY2024", "FY", None)),
        ("2024A", ("FY2024", "FY", "actual")),
        ("2025E", ("FY2025", "FY", "projected")),
        ("Budget 2025", ("FY2025", "FY", "budget")),
        ("2025 Forecast", ("FY2025", "FY", "projected")),
        ("Q3'24", ("Q3 2024", "Q", None)),
        ("1H24", ("H1 2024", "H", None)),
        ("Jan-24", ("2024-01", "M", None)),
        ("LTM Sep-2025", ("LTM 2025", "LTM", "ltm")),
        ("Revenue", None),
        ("24", None),
        ("2,024", None),
        ("Cost of sales 2024", None),
    ],
)
def test_period_headers(header: str, expected: tuple[str, str, str | None] | None) -> None:
    hint = detect_period(header)

    assert (None if hint is None else (hint.label, hint.period_type, hint.basis)) == expected


def test_date_headers_need_regular_spacing() -> None:
    years = periods_from_dates([date(2023, 12, 31), date(2024, 12, 31)])

    assert years and [p.label for p in years] == ["FY2023", "FY2024"]
    assert periods_from_dates([date(2024, 1, 31), date(2024, 5, 31), date(2024, 6, 30)]) is None


@pytest.mark.parametrize(
    ("text", "scale", "currency"),
    [
        ("($ in thousands)", "thousands", "$"),
        ("USD m", "millions", "USD"),
        ("£'000", "thousands", "£"),
        ("Figures in GBP thousands", "thousands", "GBP"),
        ("Amounts in $bn", "billions", "$"),
    ],
)
def test_unit_statements(text: str, scale: str, currency: str) -> None:
    stated = detect_units(text)

    assert stated is not None and (stated.scale, stated.currency) == (scale, currency)


def test_plain_text_and_formatted_numbers_are_not_unit_statements() -> None:
    assert detect_units("Revenue") is None
    assert detect_units("$ 1,234") is None
    # A number ending in 000 is just a number, not a "'000" unit statement.
    assert detect_units("230,000") is None
    assert detect_units("1.000.000") is None
    assert detect_units("000s") is not None


@pytest.mark.parametrize(
    ("number_format", "expected"),
    [
        ("#,##0", None),
        ("#,##0,", ("thousands", None)),
        ('#,##0,,"m"', ("millions", None)),
        ('"$"#,##0', (None, "$")),
        ("[$€-407] #,##0.00", (None, "€")),
        ("0.0%", None),
    ],
)
def test_number_formats(number_format: str, expected: Any) -> None:
    implied = units_from_number_format(number_format)

    assert (None if implied is None else (implied.scale, implied.currency)) == expected


@pytest.mark.parametrize(
    ("text", "decimal_comma", "expected"),
    [
        ("(1,234)", False, -1234.0),
        ("€ 12", False, 12.0),
        ("−45", False, -45.0),  # the Unicode minus sign
        ("–45", False, -45.0),  # an en dash used as a minus
        ("- 5", False, -5.0),
        ("1.234,56", False, None),  # ambiguous without knowing the convention: refused
        ("1.234,56", True, 1234.56),
        ("n/a", False, None),
    ],
)
def test_cell_numbers(text: str, decimal_comma: bool, expected: float | None) -> None:
    assert parse_cell_number(text, decimal_comma=decimal_comma) == expected
