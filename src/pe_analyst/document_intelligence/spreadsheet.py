"""Spreadsheet ingestion: XLSX/XLSM (openpyxl), legacy XLS (xlrd) and CSV.

Rules this component keeps:

* **Formulas and saved values are separate.** XLSX is read twice: once for formulas, once for
  the values the file last saved. A formula's saved value is kept as ``cached_value``; when
  the file was saved without calculating, it stays None with a warning. Nothing is ever
  recalculated here.
* **The saved value is not trusted blindly.** For ``=SUM(range)`` cells on the same sheet, the
  saved result is compared with the sum of the cells it covers, and a mismatch is reported.
* **Nothing is dropped.** Hidden sheets, rows and columns are read and flagged ``hidden``.
  Merged ranges are kept on their top-left cell. Comments and long text are kept as text
  blocks with their cell address.
* **Units are recorded, not applied.** Stated units ("$ in thousands") and number formats
  that change what the sheet *shows* (``#,##0,``) are reported as unit hints; every number
  stays as stored.
* **No layout is assumed.** A sheet is split into tables at blank rows. Column headers are read
  as periods only when they look like periods. Total rows are flagged by label or SUM formula.

Limits: sheets larger than ``MAX_CELLS_PER_SHEET`` are read up to the limit, with a warning.
Tables side by side, separated only by a blank column, come out as one table.
"""

from __future__ import annotations

import csv
import io
import re
import warnings
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Literal

from .charts import xlsx_charts
from .extraction import (
    Cell,
    ColumnHeader,
    ExtractionMethod,
    NamedRange,
    ProcessedDocument,
    SheetInfo,
    SheetRangeLocator,
    Table,
    TextBlock,
    UnitHint,
    a1,
)
from .structure import (
    detect_period,
    detect_units,
    is_total_row,
    parse_cell_number,
    periods_from_dates,
    units_from_number_format,
)

MAX_CELLS_PER_SHEET = 200_000
# Text cells at least this long are kept as text blocks too (notes, footnotes, disclaimers).
NOTE_LENGTH = 60
_SUM_RANGE = re.compile(
    r"^=\s*SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)$", re.I
)


class SpreadsheetError(ValueError):
    """The file cannot be read as a spreadsheet (corrupt, encrypted, wrong format)."""


@dataclass(slots=True)
class RawCell:
    """One non-empty cell as read from the file, before tables are formed."""

    value: Any  # typed value, or the saved result for formula cells
    formula: str | None = None
    number_format: str | None = None
    hidden: bool = False
    merged_range: str | None = None
    comment: str | None = None


@dataclass(slots=True)
class RawSheet:
    name: str
    index: int
    hidden: bool
    cells: dict[tuple[int, int], RawCell] = field(default_factory=dict)  # zero-based (r, c)
    merged_ranges: list[str] = field(default_factory=list)
    dimensions: str | None = None
    truncated: bool = False


@dataclass(slots=True)
class SpreadsheetResult:
    document: ProcessedDocument
    # (sheet number, text) for classification: sheet name plus its first rows.
    pages: list[tuple[int, str]]


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def _column_index(letters: str) -> int:
    index = 0
    for char in letters.upper():
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _read_xlsx(path: Path) -> tuple[list[RawSheet], list[NamedRange], list[str]]:
    from openpyxl import load_workbook
    from openpyxl.worksheet.formula import ArrayFormula

    notes: list[str] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # openpyxl warns about unsupported extensions
            formulas = load_workbook(path, data_only=False)
            values = load_workbook(path, data_only=True)
    except zipfile.BadZipFile as error:
        raise SpreadsheetError(
            "The file is not a readable workbook. If it is password-protected, remove the "
            "password and upload it again."
        ) from error
    except Exception as error:  # noqa: BLE001 - openpyxl raises many types
        raise SpreadsheetError(f"Unable to read workbook: {error}") from error

    sheets: list[RawSheet] = []
    uncached = 0
    for index, sheet in enumerate(formulas.worksheets):
        saved = values[sheet.title]
        raw = RawSheet(
            name=sheet.title,
            index=index,
            hidden=sheet.sheet_state != "visible",
            merged_ranges=[str(merged) for merged in sheet.merged_cells.ranges],
            dimensions=sheet.dimensions,
        )
        hidden_rows = {r for r, dim in sheet.row_dimensions.items() if dim.hidden}
        hidden_cols = {
            _column_index(letter) for letter, dim in sheet.column_dimensions.items() if dim.hidden
        }
        merged_top_left = {
            (m.min_row - 1, m.min_col - 1): str(m) for m in sheet.merged_cells.ranges
        }
        max_row = sheet.max_row
        if sheet.max_row * max(sheet.max_column, 1) > MAX_CELLS_PER_SHEET:
            max_row = max(1, MAX_CELLS_PER_SHEET // max(sheet.max_column, 1))
            raw.truncated = True
        for row in sheet.iter_rows(min_row=1, max_row=max_row):
            for cell in row:
                value = cell.value
                comment = cell.comment.text.strip() if cell.comment else None
                if value is None and comment is None:
                    continue
                r, c = cell.row - 1, cell.column - 1
                formula: str | None = None
                if isinstance(value, ArrayFormula):
                    formula = value.text if str(value.text).startswith("=") else f"={value.text}"
                elif cell.data_type == "f" and isinstance(value, str):
                    formula = value
                if formula is not None:
                    value = saved.cell(row=cell.row, column=cell.column).value
                    if value is None:
                        uncached += 1
                raw.cells[(r, c)] = RawCell(
                    value=value,
                    formula=formula,
                    number_format=cell.number_format,
                    hidden=(cell.row in hidden_rows) or (c in hidden_cols),
                    merged_range=merged_top_left.get((r, c)),
                    comment=comment,
                )
        sheets.append(raw)

    if uncached:
        notes.append(
            f"{uncached} formula cells have no saved result (the file was saved without "
            "calculating). Their values are unknown and were not recalculated; open and save "
            "the workbook in Excel to include them."
        )
    named: list[NamedRange] = []
    try:
        for name, definition in formulas.defined_names.items():
            named.append(NamedRange(name=name, destination=str(definition.attr_text)))
        for sheet in formulas.worksheets:
            for name, definition in sheet.defined_names.items():
                named.append(
                    NamedRange(name=f"{sheet.title}!{name}", destination=str(definition.attr_text))
                )
    except AttributeError:  # older openpyxl layouts; names are a convenience, not required
        pass
    return sheets, named, notes


def _read_xls(path: Path) -> tuple[list[RawSheet], list[NamedRange], list[str]]:
    import xlrd

    try:
        book = xlrd.open_workbook(str(path), formatting_info=True)
    except Exception as error:  # noqa: BLE001 - xlrd raises many types
        raise SpreadsheetError(f"Unable to read XLS workbook: {error}") from error

    notes = [
        "Legacy XLS files keep values only: formulas cannot be read from this format. Save the "
        "workbook as XLSX to keep its formulas."
    ]
    sheets: list[RawSheet] = []
    for index in range(book.nsheets):
        sheet = book.sheet_by_index(index)
        raw = RawSheet(name=sheet.name, index=index, hidden=sheet.visibility != 0)
        merged_top_left: dict[tuple[int, int], str] = {}
        for rlo, rhi, clo, chi in sheet.merged_cells:
            label = f"{a1(rlo, clo)}:{a1(rhi - 1, chi - 1)}"
            raw.merged_ranges.append(label)
            merged_top_left[(rlo, clo)] = label
        rows = sheet.nrows
        if rows * max(sheet.ncols, 1) > MAX_CELLS_PER_SHEET:
            rows = max(1, MAX_CELLS_PER_SHEET // max(sheet.ncols, 1))
            raw.truncated = True
        for r in range(rows):
            row_hidden = bool(getattr(sheet.rowinfo_map.get(r), "hidden", False))
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    continue
                value: Any = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(cell.value, book.datemode)
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(cell.value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(cell.value, "#ERROR")
                xf = book.xf_list[sheet.cell_xf_index(r, c)]
                fmt = book.format_map.get(xf.format_key)
                col_hidden = bool(getattr(sheet.colinfo_map.get(c), "hidden", False))
                raw.cells[(r, c)] = RawCell(
                    value=value,
                    number_format=fmt.format_str if fmt else None,
                    hidden=row_hidden or col_hidden,
                    merged_range=merged_top_left.get((r, c)),
                )
        if sheet.nrows and sheet.ncols:
            raw.dimensions = f"A1:{a1(sheet.nrows - 1, sheet.ncols - 1)}"
        sheets.append(raw)
    named = [
        NamedRange(name=name.name, destination=str(name.formula_text or ""))
        for name in book.name_obj_list
        if name.name
    ]
    return sheets, named, notes


def _decode_csv(data: bytes) -> tuple[str, list[str]]:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text, []
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace"), [
        "The CSV is not UTF-8; it was read as Windows-1252. Check accented names and symbols."
    ]


def _read_csv(path: Path, sheet_name: str) -> tuple[list[RawSheet], list[str], bool]:
    text, notes = _decode_csv(path.read_bytes())
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))

    # A semicolon file whose numbers end in ",dd" uses decimal commas ("1.234,56").
    tokens = [value.strip() for row in rows for value in row if re.search(r"\d", value)]
    comma_decimal = sum(bool(re.fullmatch(r"\(?-?[\d.]*\d,\d{1,4}\)?", t)) for t in tokens)
    point_decimal = sum(bool(re.fullmatch(r"\(?-?[\d,]*\d\.\d{1,4}\)?", t)) for t in tokens)
    decimal_comma = delimiter == ";" and comma_decimal > point_decimal
    if decimal_comma:
        notes.append(
            "Numbers were read with a decimal comma (1.234,56 = 1234.56), as the file uses "
            "semicolons and comma decimals. Check one figure against the source."
        )

    raw = RawSheet(name=sheet_name, index=0, hidden=False)
    for r, row in enumerate(rows):
        if r * max(len(row), 1) > MAX_CELLS_PER_SHEET:
            raw.truncated = True
            break
        for c, value in enumerate(row):
            if value.strip():
                raw.cells[(r, c)] = RawCell(value=value.strip())
    if rows:
        width = max(len(row) for row in rows)
        raw.dimensions = f"A1:{a1(len(rows) - 1, max(width - 1, 0))}"
    return [raw], notes, decimal_comma


# ---------------------------------------------------------------------------
# From cells to tables
# ---------------------------------------------------------------------------


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _cell_number(value: Any, *, decimal_comma: bool) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        return parse_cell_number(value, decimal_comma=decimal_comma)
    return None


def _blocks(rows: Iterable[int]) -> list[list[int]]:
    """Consecutive row numbers grouped; a gap of one or more blank rows starts a new block."""

    blocks: list[list[int]] = []
    for row in sorted(rows):
        if blocks and row == blocks[-1][-1] + 1:
            blocks[-1].append(row)
        else:
            blocks.append([row])
    return blocks


def _headers(
    grid: dict[tuple[int, int], RawCell], rows: list[int], first_col: int, last_col: int
) -> tuple[int | None, list[ColumnHeader]]:
    """The first row (within the first three) whose cells read as periods, and its headers."""

    for row in rows[:3]:
        texts = {
            c: grid[(row, c)].value for c in range(first_col, last_col + 1) if (row, c) in grid
        }
        hints = {c: detect_period(v) for c, v in texts.items() if isinstance(v, str)}
        found = {c: h for c, h in hints.items() if h is not None}
        dated = {c: v for c, v in texts.items() if isinstance(v, date | datetime)}
        if len(dated) >= 2:
            ordered = sorted(dated)
            inferred = periods_from_dates([dated[c] for c in ordered])
            if inferred:
                found.update(dict(zip(ordered, inferred, strict=True)))
        if len(found) >= 2:
            headers = []
            for c in range(first_col, last_col + 1):
                if (row, c) not in grid:
                    continue
                hint = found.get(c)
                headers.append(
                    ColumnHeader(
                        column=c - first_col,
                        text=_cell_text(grid[(row, c)].value),
                        period_label=hint.label if hint else None,
                        period_type=hint.period_type if hint else None,
                        basis_hint=hint.basis if hint else None,
                    )
                )
            return row, headers
    return None, []


def _check_sums(
    sheet: RawSheet, warnings_out: list[str], *, decimal_comma: bool
) -> None:
    """Compare each same-sheet ``=SUM(range)``'s saved result with the sum of its range."""

    for (r, c), cell in sheet.cells.items():
        if not cell.formula or cell.value is None or isinstance(cell.value, bool):
            continue
        match = _SUM_RANGE.match(cell.formula.replace(" ", ""))
        if not match or not isinstance(cell.value, int | float):
            continue
        c0, r0, c1, r1 = (
            _column_index(match.group(1)), int(match.group(2)) - 1,
            _column_index(match.group(3)), int(match.group(4)) - 1,
        )
        total = 0.0
        for rr in range(min(r0, r1), max(r0, r1) + 1):
            for cc in range(min(c0, c1), max(c0, c1) + 1):
                source = sheet.cells.get((rr, cc))
                number = _cell_number(source.value, decimal_comma=decimal_comma) if source else None
                if number is not None and not isinstance(source.value, str):  # type: ignore[union-attr]
                    total += number
        saved = float(cell.value)
        if abs(saved - total) > max(0.005 * max(abs(saved), abs(total)), 0.01):
            warnings_out.append(
                f"{sheet.name}!{a1(r, c)}: the saved result {_cell_text(saved)} differs from the "
                f"sum of {match.group(1)}{match.group(2)}:{match.group(3)}{match.group(4)} "
                f"({_cell_text(round(total, 6))}). The workbook may have been edited without "
                "recalculating; check this figure before using it."
            )


def _sheet_tables(
    sheet: RawSheet,
    method: ExtractionMethod,
    *,
    decimal_comma: bool,
    start_id: int,
) -> tuple[list[Table], list[UnitHint], list[TextBlock]]:
    grid = sheet.cells
    tables: list[Table] = []
    hints: list[UnitHint] = []
    notes: list[TextBlock] = []

    def locator(ref: str) -> SheetRangeLocator:
        return SheetRangeLocator(sheet=sheet.name, range=ref)

    seen_formats: set[str] = set()
    for (r, c), cell in sorted(grid.items()):
        if isinstance(cell.value, str):
            stated = detect_units(cell.value)
            if stated and r < 15:
                hints.append(
                    UnitHint(
                        text=cell.value, scale=stated.scale, currency=stated.currency,
                        locator=locator(a1(r, c)),
                    )
                )
            if len(cell.value) >= NOTE_LENGTH:
                notes.append(
                    TextBlock(
                        text=cell.value, locator=locator(a1(r, c)), method=method, confidence=1.0
                    )
                )
        if cell.comment:
            notes.append(
                TextBlock(
                    text=f"Comment: {cell.comment}", locator=locator(a1(r, c)), method=method,
                    confidence=1.0,
                )
            )
        fmt = cell.number_format
        if fmt and fmt not in seen_formats and isinstance(cell.value, int | float):
            seen_formats.add(fmt)
            implied = units_from_number_format(fmt)
            if implied:
                shown = (
                    f'number format "{fmt}" shows values in {implied.scale}; the stored values '
                    "are unscaled"
                    if implied.scale
                    else f'number format "{fmt}" shows currency {implied.currency}'
                )
                hints.append(
                    UnitHint(
                        text=shown, scale=implied.scale, currency=implied.currency,
                        locator=locator(a1(r, c)),
                    )
                )

    for block in _blocks({r for r, _ in grid}):
        block_cells = [(r, c) for (r, c) in grid if r in set(block)]
        if len(block_cells) == 1:
            # A lone cell is a label or note, not a table; keep it as text.
            (r, c), = block_cells
            lone = grid[(r, c)]
            if isinstance(lone.value, str) and len(lone.value) < NOTE_LENGTH:
                notes.append(
                    TextBlock(
                        text=lone.value, locator=locator(a1(r, c)), method=method, confidence=1.0
                    )
                )
            if isinstance(lone.value, str):
                continue
        columns = [c for (_, c) in block_cells]
        first_col, last_col = min(columns), max(columns)
        title = None
        first_row_cells = [c for c in range(first_col, last_col + 1) if (block[0], c) in grid]
        if (
            len(block) > 1
            and len(first_row_cells) == 1
            and isinstance(grid[(block[0], first_row_cells[0])].value, str)
            and detect_period(grid[(block[0], first_row_cells[0])].value) is None
        ):
            title = str(grid[(block[0], first_row_cells[0])].value)
        _, headers = _headers(grid, block, first_col, last_col)

        cells: list[Cell] = []
        total_rows: list[int] = []
        for i, r in enumerate(block):
            label = None
            formulas: list[str | None] = []
            for c in range(first_col, last_col + 1):
                raw = grid.get((r, c))
                if raw is None:
                    continue
                if label is None and isinstance(raw.value, str) and raw.formula is None:
                    label = raw.value
                formulas.append(raw.formula)
                cached = raw.value if raw.formula is not None else None
                if isinstance(cached, datetime | date):
                    cached = _cell_text(cached)
                cells.append(
                    Cell(
                        row=i,
                        column=c - first_col,
                        text=_cell_text(raw.value),
                        number=_cell_number(raw.value, decimal_comma=decimal_comma),
                        formula=raw.formula,
                        cached_value=cached,
                        number_format=raw.number_format
                        if raw.number_format not in (None, "General")
                        else None,
                        merged_range=raw.merged_range,
                        hidden=raw.hidden or sheet.hidden,
                        locator=locator(a1(r, c)),
                    )
                )
            if is_total_row(label, formulas):
                total_rows.append(i)
        tables.append(
            Table(
                id=f"t{start_id + len(tables) + 1}",
                title=title,
                locator=locator(f"{a1(block[0], first_col)}:{a1(block[-1], last_col)}"),
                method=method,
                n_rows=len(block),
                n_columns=last_col - first_col + 1,
                cells=cells,
                headers=headers,
                total_rows=total_rows,
            )
        )
    return tables, hints, notes


def _assemble(
    document_id: str,
    file_name: str,
    fmt: Literal["xlsx", "xls", "csv"],
    processor: str,
    version: str,
    method: ExtractionMethod,
    sheets: list[RawSheet],
    named: list[NamedRange],
    notes: list[str],
    *,
    decimal_comma: bool = False,
) -> SpreadsheetResult:
    tables: list[Table] = []
    hints: list[UnitHint] = []
    text_blocks: list[TextBlock] = []
    warnings_out = list(notes)
    pages: list[tuple[int, str]] = []
    for sheet in sheets:
        if sheet.truncated:
            warnings_out.append(
                f"Sheet {sheet.name!r} is larger than {MAX_CELLS_PER_SHEET:,} cells; only its "
                "first rows were read."
            )
        if sheet.hidden:
            warnings_out.append(
                f"Sheet {sheet.name!r} is hidden in the workbook. It was read; its contents "
                "may be workings or superseded figures."
            )
        _check_sums(sheet, warnings_out, decimal_comma=decimal_comma)
        sheet_tables, sheet_hints, sheet_notes = _sheet_tables(
            sheet, method, decimal_comma=decimal_comma, start_id=len(tables)
        )
        tables.extend(sheet_tables)
        hints.extend(sheet_hints)
        text_blocks.extend(sheet_notes)
        first_rows = sorted({r for r, _ in sheet.cells})[:40]
        page_text = " ".join(
            _cell_text(sheet.cells[(r, c)].value)
            for (r, c) in sorted(sheet.cells)
            if r in set(first_rows)
        )
        pages.append((sheet.index + 1, f"{sheet.name}\n{page_text}"))

    hidden_sheets = {sheet.name for sheet in sheets if sheet.hidden}
    hidden_cells = sum(
        cell.hidden
        for table in tables
        if table.locator.kind == "sheet_range" and table.locator.sheet not in hidden_sheets
        for cell in table.cells
    )
    if hidden_cells:
        warnings_out.append(
            f"{hidden_cells} cells are in hidden rows or columns. They were read and are "
            "flagged hidden."
        )
    if not tables:
        warnings_out.append("No data was found in the file.")

    document = ProcessedDocument(
        document_id=document_id,
        file_name=file_name,
        format=fmt,
        processor=processor,
        processor_version=version,
        page_count=len(sheets),
        text_blocks=text_blocks,
        tables=tables,
        sheets=[
            SheetInfo(
                name=sheet.name, index=sheet.index, hidden=sheet.hidden,
                dimensions=sheet.dimensions, merged_ranges=sheet.merged_ranges,
            )
            for sheet in sheets
        ],
        named_ranges=named,
        unit_hints=hints,
        warnings=warnings_out,
    )
    return SpreadsheetResult(document=document, pages=pages)


def read_xlsx(path: Path, document_id: str, file_name: str, version: str) -> SpreadsheetResult:
    sheets, named, notes = _read_xlsx(path)
    result = _assemble(
        document_id, file_name, "xlsx", "xlsx", version, "xlsx_cell", sheets, named, notes
    )
    # Native charts: their series are read from the cells they reference.
    cells = {sheet.name: {k: v.value for k, v in sheet.cells.items()} for sheet in sheets}
    charts, chart_notes = xlsx_charts(path, cells)
    if charts or chart_notes:
        result.document = result.document.model_copy(
            update={"charts": charts, "warnings": [*result.document.warnings, *chart_notes]}
        )
    return result


def read_xls(path: Path, document_id: str, file_name: str, version: str) -> SpreadsheetResult:
    sheets, named, notes = _read_xls(path)
    return _assemble(
        document_id, file_name, "xls", "xls", version, "xls_cell", sheets, named, notes
    )


def read_csv(path: Path, document_id: str, file_name: str, version: str) -> SpreadsheetResult:
    sheets, notes, decimal_comma = _read_csv(path, Path(file_name).stem or "csv")
    return _assemble(
        document_id, file_name, "csv", "csv", version, "csv_cell", sheets, [], notes,
        decimal_comma=decimal_comma,
    )


__all__ = [
    "MAX_CELLS_PER_SHEET",
    "SpreadsheetError",
    "SpreadsheetResult",
    "read_csv",
    "read_xls",
    "read_xlsx",
]
