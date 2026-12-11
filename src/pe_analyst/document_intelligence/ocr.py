"""OCR for scanned PDF pages and images: words with confidence and position, rebuilt into
lines, paragraphs and tables.

Tesseract supplies the words, each with a confidence and a bounding box. Everything after
that is deterministic geometry, done here so it can be tested without Tesseract:

* **lines**: words grouped by vertical overlap, then sorted left to right;
* **cells**: a gap wider than ``CELL_GAP`` x the typical word height starts a new cell;
* **tables**: runs of two or more lines with several cells, at least one numeric. Columns
  are aligned by the cells' right edges (figures are right-aligned), with the row label as
  column 0;
* **paragraphs**: consecutive non-table lines.

Every element keeps its box and the lowest word confidence it was built from, so a doubtful
figure stays visibly doubtful. No LLM is involved, and nothing is corrected or guessed: a
misread digit stays misread, with its confidence, for the analyst to review.

Tesseract is a system program (``apt install tesseract-ocr``; on Windows the UB Mannheim
build). Without it, ``tesseract_available()`` is False and callers report that OCR is
unavailable instead of failing.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .extraction import (
    BoundingBox,
    Cell,
    ColumnHeader,
    ImageRegionLocator,
    PdfPageLocator,
    Table,
    TextBlock,
)
from .models import ExtractedTable
from .structure import detect_period, parse_cell_number

if TYPE_CHECKING:
    from PIL.Image import Image

OCR_DPI = 300
# Words below this confidence (0-100) are counted as doubtful in the summary.
LOW_CONFIDENCE = 60
# A horizontal gap wider than this many word-heights separates two cells.
CELL_GAP = 1.2
# A page whose text layer has fewer characters than this is treated as scanned.
MIN_TEXT_CHARS = 25
_TESSERACT_CONFIG = "--psm 6"


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    confidence: float  # 0-100
    left: float
    top: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.left + self.width

    @property
    def bottom(self) -> float:
        return self.top + self.height


@dataclass(slots=True)
class OcrCell:
    words: list[OcrWord]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def left(self) -> float:
        return min(w.left for w in self.words)

    @property
    def right(self) -> float:
        return max(w.right for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def confidence(self) -> float:
        return min(w.confidence for w in self.words)


@dataclass(slots=True)
class OcrLine:
    words: list[OcrWord]
    cells: list[OcrCell] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def is_tabular(self) -> bool:
        return len(self.cells) >= 2 and any(
            parse_cell_number(cell.text) is not None for cell in self.cells[1:]
        )


@dataclass(slots=True)
class OcrPage:
    """One OCR'd page or image frame, in the shapes downstream code needs."""

    number: int
    text: str
    text_blocks: list[TextBlock]
    tables: list[Table]
    # Row lists for the existing statement extraction (``DocumentIntelligenceService``).
    extracted_tables: list[ExtractedTable]
    mean_confidence: float  # 0-1
    low_confidence_words: int
    word_count: int


# ---------------------------------------------------------------------------
# Tesseract
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def tesseract_available() -> bool:
    try:
        import pytesseract  # type: ignore[import-untyped]

        pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001 - not installed, not on PATH, or broken
        return False
    return True


def tesseract_version() -> str:
    try:
        import pytesseract

        return f"tesseract {pytesseract.get_tesseract_version()}"
    except Exception:  # noqa: BLE001
        return "tesseract (unknown version)"


def read_words(image: Image) -> list[OcrWord]:
    """Tesseract's words for an image, with confidences. Empty and non-word boxes dropped."""

    import pytesseract

    data = pytesseract.image_to_data(
        image, config=_TESSERACT_CONFIG, output_type=pytesseract.Output.DICT
    )
    words = []
    for i, text in enumerate(data["text"]):
        confidence = float(data["conf"][i])
        if not str(text).strip() or confidence < 0:
            continue
        words.append(
            OcrWord(
                text=str(text).strip(),
                confidence=confidence,
                left=float(data["left"][i]),
                top=float(data["top"][i]),
                width=float(data["width"][i]),
                height=float(data["height"][i]),
            )
        )
    return words


def prepare_image(image: Image) -> Image:
    """Grayscale, upright (EXIF), contrast-stretched, and enlarged when small (screenshots),
    which is what Tesseract reads best."""

    from PIL import ImageOps

    prepared = ImageOps.exif_transpose(image) or image
    prepared = ImageOps.autocontrast(prepared.convert("L"))
    if prepared.width < 1500:
        factor = 2
        prepared = prepared.resize((prepared.width * factor, prepared.height * factor))
    return prepared


def render_pdf_page(path: str, page_index: int, dpi: int = OCR_DPI) -> Image:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(path)
    try:
        page = document[page_index]
        bitmap = page.render(scale=dpi / 72)
        image: Image = bitmap.to_pil()
        page.close()
        return image
    finally:
        document.close()


# ---------------------------------------------------------------------------
# Geometry: words -> lines -> cells -> tables
# ---------------------------------------------------------------------------


def group_lines(words: Sequence[OcrWord]) -> list[OcrLine]:
    """Words sharing most of their height belong to one line."""

    lines: list[OcrLine] = []
    for word in sorted(words, key=lambda w: (w.top + w.height / 2, w.left)):
        for line in reversed(lines[-3:]):
            overlap = min(line.bottom, word.bottom) - max(line.top, word.top)
            if overlap >= 0.5 * min(word.height, line.bottom - line.top):
                line.words.append(word)
                break
        else:
            lines.append(OcrLine(words=[word]))
    for line in lines:
        line.words.sort(key=lambda w: w.left)
    lines.sort(key=lambda line: line.top)
    return lines


def split_cells(lines: Sequence[OcrLine], word_height: float) -> None:
    """Fill each line's ``cells``: a wide gap between words starts a new cell."""

    gap = CELL_GAP * word_height
    for line in lines:
        line.cells = []
        for word in line.words:
            if line.cells and word.left - line.cells[-1].right <= gap:
                line.cells[-1].words.append(word)
            else:
                line.cells.append(OcrCell(words=[word]))


def _column_anchors(rows: Sequence[OcrLine], tolerance: float) -> list[float]:
    """Right edges of the value cells, clustered: one anchor per column."""

    edges = sorted(cell.right for line in rows for cell in line.cells[1:])
    anchors: list[list[float]] = []
    for edge in edges:
        if anchors and edge - anchors[-1][-1] <= tolerance:
            anchors[-1].append(edge)
        else:
            anchors.append([edge])
    return [statistics.median(group) for group in anchors]


Locate = Any  # Callable[[float, float, float, float], locator]


def _table_from_lines(
    rows: Sequence[OcrLine], table_id: str, word_height: float, locate: Locate
) -> tuple[Table, list[list[str | None]]]:
    anchors = _column_anchors(rows, tolerance=2.5 * word_height)
    cells: list[Cell] = []
    grid_rows: list[list[str | None]] = []
    for r, line in enumerate(rows):
        grid: list[str | None] = [None] * (len(anchors) + 1)
        label: OcrCell | None = line.cells[0]
        values = line.cells[1:]
        # A row with no label (it starts with a figure or a period header) is aligned entirely
        # by the value columns.
        first_text = line.cells[0].text
        if parse_cell_number(first_text) is not None or detect_period(first_text) is not None:
            label, values = None, list(line.cells)
        placed: list[tuple[int, OcrCell]] = [(0, label)] if label is not None else []
        for cell in values:
            column = 1 + min(range(len(anchors)), key=lambda i: abs(anchors[i] - cell.right))
            placed.append((column, cell))
        for column, cell in placed:
            grid[column] = cell.text if grid[column] is None else f"{grid[column]} {cell.text}"
            cells.append(
                Cell(
                    row=r,
                    column=column,
                    text=cell.text,
                    number=parse_cell_number(cell.text) if column else None,
                    locator=locate(cell.left, cell.top, cell.right, cell.bottom),
                    confidence=round(cell.confidence / 100, 3),
                )
            )
        grid_rows.append(grid)

    top, bottom = min(line.top for line in rows), max(line.bottom for line in rows)
    left = min(cell.left for line in rows for cell in line.cells)
    right = max(cell.right for line in rows for cell in line.cells)
    confidence = min((cell.confidence for cell in cells), default=0.0)
    headers: list[ColumnHeader] = []
    header_cells = [built for built in cells if built.row == 0]
    periods = {built.column: detect_period(built.text) for built in header_cells}
    if sum(hint is not None for hint in periods.values()) >= 2:
        for built in header_cells:
            hint = periods[built.column]
            headers.append(
                ColumnHeader(
                    column=built.column,
                    text=built.text,
                    period_label=hint.label if hint else None,
                    period_type=hint.period_type if hint else None,
                    basis_hint=hint.basis if hint else None,
                )
            )
    table = Table(
        id=table_id,
        locator=locate(left, top, right, bottom),
        method="ocr",
        n_rows=len(rows),
        n_columns=len(anchors) + 1,
        cells=cells,
        headers=headers,
        confidence=confidence,
    )
    return table, grid_rows


def layout_page(
    words: Sequence[OcrWord],
    number: int,
    locate: Locate,
    *,
    table_offset: int = 0,
) -> OcrPage:
    """Lines, paragraphs and tables from one page's words. ``locate(x0, y0, x1, y1)`` turns
    pixel coordinates into the page's locator (PDF points or image pixels)."""

    if not words:
        return OcrPage(number, "", [], [], [], 0.0, 0, 0)
    word_height = statistics.median(w.height for w in words)
    lines = group_lines(words)
    split_cells(lines, word_height)

    tables: list[Table] = []
    extracted: list[ExtractedTable] = []
    blocks: list[TextBlock] = []
    paragraph: list[OcrLine] = []
    run: list[OcrLine] = []

    def flush_paragraph() -> None:
        if not paragraph:
            return
        all_words = [w for line in paragraph for w in line.words]
        blocks.append(
            TextBlock(
                text="\n".join(line.text for line in paragraph),
                locator=locate(
                    min(w.left for w in all_words), min(w.top for w in all_words),
                    max(w.right for w in all_words), max(w.bottom for w in all_words),
                ),
                method="ocr",
                confidence=round(statistics.mean(w.confidence for w in all_words) / 100, 3),
            )
        )
        paragraph.clear()

    def flush_run() -> None:
        if len(run) >= 2:
            table, rows = _table_from_lines(
                run, f"t{table_offset + len(tables) + 1}", word_height, locate
            )
            tables.append(table)
            extracted.append(ExtractedTable(page_number=number, rows=rows))
        else:
            paragraph.extend(run)
        run.clear()

    def is_period_header(line: OcrLine) -> bool:
        return sum(detect_period(cell.text) is not None for cell in line.cells) >= 2

    for line in lines:
        if line.is_tabular:
            if not run and paragraph and is_period_header(paragraph[-1]):
                # "FY2023  FY2024" just above the figures is the table's header row.
                run.append(paragraph.pop())
            flush_paragraph()
            run.append(line)
        else:
            flush_run()
            paragraph.append(line)
    flush_run()
    flush_paragraph()

    low = sum(word.confidence < LOW_CONFIDENCE for word in words)
    return OcrPage(
        number=number,
        text="\n".join(line.text for line in lines),
        text_blocks=blocks,
        tables=tables,
        extracted_tables=extracted,
        mean_confidence=round(statistics.mean(w.confidence for w in words) / 100, 3),
        low_confidence_words=low,
        word_count=len(words),
    )


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def _pdf_locator(dpi: int, page: int) -> Locate:
    scale = 72 / dpi

    def locate(x0: float, y0: float, x1: float, y1: float) -> PdfPageLocator:
        return PdfPageLocator(
            page=page,
            bbox=BoundingBox(
                x0=round(x0 * scale, 2), y0=round(y0 * scale, 2),
                x1=round(x1 * scale, 2), y1=round(y1 * scale, 2), unit="pt",
            ),
        )

    return locate


def _image_locator(frame: int, scale: float) -> Locate:
    def locate(x0: float, y0: float, x1: float, y1: float) -> ImageRegionLocator:
        return ImageRegionLocator(
            frame=frame,
            bbox=BoundingBox(
                x0=round(x0 / scale, 1), y0=round(y0 / scale, 1),
                x1=round(x1 / scale, 1), y1=round(y1 / scale, 1), unit="px",
            ),
        )

    return locate


def ocr_pdf_page(path: str, page_number: int, *, table_offset: int = 0) -> OcrPage:
    image = render_pdf_page(path, page_number - 1, OCR_DPI)
    prepared = prepare_image(image)
    # ``prepare_image`` may have enlarged the render; map boxes back to the render's pixels.
    factor = prepared.width / image.width
    words = [
        OcrWord(w.text, w.confidence, w.left / factor, w.top / factor, w.width / factor,
                w.height / factor)
        for w in read_words(prepared)
    ]
    return layout_page(
        words, page_number, _pdf_locator(OCR_DPI, page_number), table_offset=table_offset
    )


def ocr_image_frames(path: str) -> list[OcrPage]:
    """Every frame of an image file (one for PNG/JPEG, several for a multi-page TIFF)."""

    from PIL import Image, ImageSequence

    pages: list[OcrPage] = []
    table_offset = 0
    with Image.open(path) as source:
        for index, frame in enumerate(ImageSequence.Iterator(source), start=1):
            original = frame.copy()
            prepared = prepare_image(original)
            scale = prepared.width / max(original.width, 1)
            page = layout_page(
                read_words(prepared), index, _image_locator(index, scale),
                table_offset=table_offset,
            )
            table_offset += len(page.tables)
            pages.append(page)
    return pages



__all__ = [
    "LOW_CONFIDENCE",
    "MIN_TEXT_CHARS",
    "OCR_DPI",
    "OcrPage",
    "OcrWord",
    "group_lines",
    "layout_page",
    "ocr_image_frames",
    "ocr_pdf_page",
    "prepare_image",
    "read_words",
    "render_pdf_page",
    "split_cells",
    "tesseract_available",
    "tesseract_version",
]
