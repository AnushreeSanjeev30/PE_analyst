"""The format-neutral extraction output every processor produces, and where it is stored.

A ``ProcessedDocument`` is what was *read* from a file: text blocks, tables of cells, sheet
structure, and hints (units, periods, totals) found in the file itself. It is not yet a set of
financial facts. Phase 3 turns it into canonical facts, the review gate sits on top of those,
and nothing here is changed afterwards.

Every element carries a ``SourceLocator`` saying exactly where it came from:

* ``pdf_page``: page number, plus a bounding box in PDF points when known (always for OCR);
* ``sheet_range``: worksheet and A1 range;
* ``image_region``: frame of an image file (1 for single images) and a bounding box in pixels.

* ``slide``: slide number of a presentation, the shape it came from, and its box in points.

Charts are their own element (``Chart``): the categories and series a chart plots, where they
were read from (the chart's embedded data, the cells it references, or values printed on it),
and the chart's own locator. A chart whose values could not be read is still recorded, with
``values_from = "not_read"``, so its existence is never lost and no value is invented.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from pe_analyst.core.config import Settings

ExtractionMethod = Literal[
    "pdf_text",
    "pdf_table",
    "ocr",
    "xlsx_cell",
    "xls_cell",
    "csv_cell",
    "pptx_text",
    "pptx_table",
    "pptx_chart",
    "xlsx_chart",
    "pdf_chart",
]


class BoundingBox(BaseModel):
    """``x0, y0`` top-left; ``x1, y1`` bottom-right. ``unit`` is "pt" (PDF points) or "px"."""

    model_config = ConfigDict(frozen=True)

    x0: float
    y0: float
    x1: float
    y1: float
    unit: Literal["pt", "px"]


class PdfPageLocator(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["pdf_page"] = "pdf_page"
    page: int = Field(ge=1)
    bbox: BoundingBox | None = None


class SheetRangeLocator(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["sheet_range"] = "sheet_range"
    sheet: str
    # A1 notation: "B7" for a cell, "A3:F20" for a table.
    range: str


class ImageRegionLocator(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["image_region"] = "image_region"
    # Frame of a multi-page TIFF; 1 for single images.
    frame: int = Field(ge=1)
    bbox: BoundingBox | None = None


class SlideLocator(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["slide"] = "slide"
    slide: int = Field(ge=1)
    # The shape's name in the presentation ("Chart 3", "Table 2"); "notes" for speaker notes.
    shape: str | None = None
    bbox: BoundingBox | None = None


SourceLocator = Annotated[
    PdfPageLocator | SheetRangeLocator | ImageRegionLocator | SlideLocator,
    Field(discriminator="kind"),
]


class TextBlock(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    locator: SourceLocator
    method: ExtractionMethod
    # 0-1. Text-layer PDF text is exact (1.0); OCR text carries Tesseract's word confidence.
    confidence: float = Field(ge=0.0, le=1.0)


class Cell(BaseModel):
    """One cell. What the file *shows*, what it *parses to*, and how it was *computed* are
    kept apart, so nothing downstream mistakes a cached formula result for a typed input."""

    model_config = ConfigDict(frozen=True)

    row: int = Field(ge=0)  # position within the table, from 0
    column: int = Field(ge=0)
    # The text as shown (spreadsheet: the stored value as text; OCR: the words read).
    text: str
    # The number this parses to, when it is one: "(1,234)" -> -1234.0. Never scaled by units.
    number: float | None = None
    # Spreadsheet formula, e.g. "=SUM(B2:B9)". None for typed values.
    formula: str | None = None
    # For formula cells: the result the file last saved. None means the file was saved without
    # calculating, and the value is unknown (it is never recalculated here).
    cached_value: float | str | bool | None = None
    number_format: str | None = None
    # "B7"-style range this cell spans when merged (top-left cell only).
    merged_range: str | None = None
    hidden: bool = False
    locator: SourceLocator
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class ColumnHeader(BaseModel):
    """A column's header text and, when it reads as a period, what kind."""

    model_config = ConfigDict(frozen=True)

    column: int
    text: str
    # FY2024 / Q1 2024 / Jan 2024 / LTM ... ; None when the header is not a period.
    period_label: str | None = None
    period_type: Literal["FY", "Q", "M", "H", "YTD", "LTM"] | None = None
    # As the header itself says: "2025E" -> projected, "Budget 2025" -> budget. None when the
    # header does not say; Phase 3 decides, it is never assumed here.
    basis_hint: Literal["actual", "projected", "budget", "ltm"] | None = None


class Table(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str | None = None
    locator: SourceLocator
    method: ExtractionMethod
    n_rows: int
    n_columns: int
    cells: list[Cell]
    headers: list[ColumnHeader] = Field(default_factory=list)
    # Row positions whose label or formula marks them as totals/subtotals.
    total_rows: list[int] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class ChartSeries(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str | None = None
    # One value per category; None where the chart has no value for it.
    values: list[float | None]
    # For spreadsheet charts: the cells the values come from ("'P&L'!$B$4:$E$4").
    source_ref: str | None = None


class Chart(BaseModel):
    """A chart: what it plots, as read from the file. Never estimated from drawn shapes: a
    chart's values come from its embedded data, the cells it references, or the numbers
    printed on it, or they are not read at all."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: Literal["bar", "column", "line", "pie", "area", "scatter", "other"]
    title: str | None = None
    locator: SourceLocator
    method: ExtractionMethod
    categories: list[str] = Field(default_factory=list)
    series: list[ChartSeries] = Field(default_factory=list)
    # embedded_data: the chart's own data (PowerPoint) or the cells it plots (Excel);
    # data_labels: numbers printed on the chart (PDF); not_read: found, values not read.
    values_from: Literal["embedded_data", "data_labels", "not_read"]
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class UnitHint(BaseModel):
    """A unit or currency the file states ("$ in thousands", a currency number format)."""

    model_config = ConfigDict(frozen=True)

    text: str
    scale: Literal["ones", "thousands", "millions", "billions"] | None = None
    currency: str | None = None
    locator: SourceLocator


class SheetInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    index: int
    hidden: bool = False
    dimensions: str | None = None
    merged_ranges: list[str] = Field(default_factory=list)


class NamedRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    destination: str


class OcrSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    pages: list[int]
    mean_confidence: float
    low_confidence_words: int
    engine: str


class ProcessedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    document_id: str
    file_name: str
    format: Literal["pdf", "xlsx", "xls", "csv", "image", "pptx"]
    processor: str
    processor_version: str
    page_count: int = 0
    text_blocks: list[TextBlock] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)
    sheets: list[SheetInfo] = Field(default_factory=list)
    named_ranges: list[NamedRange] = Field(default_factory=list)
    unit_hints: list[UnitHint] = Field(default_factory=list)
    ocr: OcrSummary | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def table(self, table_id: str) -> Table | None:
        return next((table for table in self.tables if table.id == table_id), None)


class ExtractionStore:
    """Stores each document's ``ProcessedDocument`` as JSON next to its report."""

    @staticmethod
    def _path(document_id: str, settings: Settings) -> Path:
        return settings.processed_data_dir / "extractions" / f"{document_id}.json"

    @classmethod
    def save(cls, document: ProcessedDocument, settings: Settings) -> None:
        path = cls._path(document.document_id, settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(document.model_dump_json(), encoding="utf-8")

    @classmethod
    def load(cls, document_id: str, settings: Settings) -> ProcessedDocument | None:
        path = cls._path(document_id, settings)
        if not path.is_file():
            return None
        return ProcessedDocument.model_validate_json(path.read_text(encoding="utf-8"))


def column_letter(index: int) -> str:
    """0 -> "A", 25 -> "Z", 26 -> "AA"."""

    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def a1(row: int, column: int) -> str:
    """Zero-based row/column to A1: (0, 0) -> "A1"."""

    return f"{column_letter(column)}{row + 1}"


__all__ = [
    "BoundingBox",
    "Cell",
    "Chart",
    "ChartSeries",
    "ColumnHeader",
    "ExtractionMethod",
    "ExtractionStore",
    "ImageRegionLocator",
    "NamedRange",
    "OcrSummary",
    "PdfPageLocator",
    "ProcessedDocument",
    "SheetInfo",
    "SheetRangeLocator",
    "SlideLocator",
    "SourceLocator",
    "Table",
    "TextBlock",
    "UnitHint",
    "a1",
    "column_letter",
]

