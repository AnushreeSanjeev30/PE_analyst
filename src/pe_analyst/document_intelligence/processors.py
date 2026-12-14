"""Format-specific document processors and the registry that picks one per upload.

Each processor turns a stored original into a ``ProcessorOutput``:

* ``extraction``: the format-neutral ``ProcessedDocument`` (text, tables, cells, each with its
  exact source location). This is what Phase 3 builds canonical facts from;
* ``result``: the PDF-shaped report the existing analysis pipeline reads. Spreadsheets get a
  report with no statement lines (their figures reach the analysis through the facts in
  Phase 3, never through invented page numbers);
* ``pages``: text for classification.

Adding a format means adding a processor here; upload, storage, jobs and status handling do not
change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path

from .charts import pdf_charts
from .extraction import (
    Cell,
    Chart,
    OcrSummary,
    PdfPageLocator,
    ProcessedDocument,
    Table,
    TextBlock,
)
from .extractor import PDFExtractionError, PDFExtractor
from .models import (
    DocumentIntelligenceResult,
    ExtractedPage,
    ExtractedPDF,
    ExtractedTable,
    SourceReference,
)
from .ocr import (
    LOW_CONFIDENCE,
    MIN_TEXT_CHARS,
    OcrPage,
    ocr_image_frames,
    ocr_pdf_page,
    tesseract_available,
    tesseract_version,
)
from .presentation import PresentationError, read_pptx
from .service import DocumentIntelligenceService
from .spreadsheet import SpreadsheetError, SpreadsheetResult, read_csv, read_xls, read_xlsx
from .structure import parse_cell_number


class ProcessingError(ValueError):
    """The document itself cannot be processed (corrupt, encrypted, unreadable). Retrying
    will not help, so the document is marked failed with this message."""


@dataclass(slots=True)
class ProcessorOutput:
    result: DocumentIntelligenceResult
    page_count: int
    extraction: ProcessedDocument
    # (page/sheet number, text) for classification.
    pages: list[tuple[int, str]] = field(default_factory=list)


class DocumentProcessor(ABC):
    name: str
    version: str
    media_type: str
    extensions: tuple[str, ...]

    @abstractmethod
    def sniff(self, head: bytes) -> bool:
        """Whether the first bytes of a file look like this format."""

    def media_type_for(self, head: bytes) -> str:
        """The stored MIME type; formats with several (images) pick by content."""

        return self.media_type

    @abstractmethod
    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput: ...


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _ocr_summary(pages: dict[int, OcrPage]) -> OcrSummary | None:
    if not pages:
        return None
    words = sum(page.word_count for page in pages.values())
    weighted = sum(page.mean_confidence * page.word_count for page in pages.values())
    return OcrSummary(
        pages=sorted(pages),
        mean_confidence=round(weighted / words, 3) if words else 0.0,
        low_confidence_words=sum(page.low_confidence_words for page in pages.values()),
        engine=tesseract_version(),
    )


def _renumber(tables: list[Table], start: int) -> list[Table]:
    return [
        table.model_copy(update={"id": f"t{start + i + 1}"}) for i, table in enumerate(tables)
    ]


def pdf_extraction(
    pdf: ExtractedPDF,
    document_id: str,
    file_name: str,
    processor: str,
    version: str,
    ocr_pages: dict[int, OcrPage] | None = None,
) -> ProcessedDocument:
    """The format-neutral view of an extracted PDF. Text-layer pages give page-level
    locators; OCR'd pages give word-derived bounding boxes and confidences."""

    ocr_pages = ocr_pages or {}
    blocks: list[TextBlock] = []
    tables: list[Table] = []
    for page in pdf.pages:
        scanned = ocr_pages.get(page.page_number)
        if scanned is not None:
            blocks.extend(scanned.text_blocks)
            tables.extend(_renumber(scanned.tables, len(tables)))
            continue
        if page.text.strip():
            blocks.append(
                TextBlock(
                    text=page.text,
                    locator=PdfPageLocator(page=page.page_number),
                    method="pdf_text",
                    confidence=1.0,
                )
            )
        for table in page.tables:
            cells = [
                Cell(
                    row=r,
                    column=c,
                    text=(value or "").strip(),
                    number=parse_cell_number(value or ""),
                    locator=PdfPageLocator(page=page.page_number),
                )
                for r, row in enumerate(table.rows)
                for c, value in enumerate(row)
                if value and value.strip()
            ]
            if not cells:
                continue
            tables.append(
                Table(
                    id=f"t{len(tables) + 1}",
                    locator=PdfPageLocator(page=page.page_number),
                    method="pdf_table",
                    n_rows=len(table.rows),
                    n_columns=max(len(row) for row in table.rows),
                    cells=cells,
                )
            )
    return ProcessedDocument(
        document_id=document_id,
        file_name=file_name,
        format="pdf",
        processor=processor,
        processor_version=version,
        page_count=pdf.page_count,
        text_blocks=blocks,
        tables=tables,
        ocr=_ocr_summary(ocr_pages),
        metadata=pdf.metadata,
    )


def _apply_ocr_confidence(
    result: DocumentIntelligenceResult, ocr_pages: dict[int, OcrPage]
) -> None:
    """Give everything read from an OCR'd page that page's OCR confidence, instead of the
    fixed confidence text-layer extraction uses. Statement lines get the *lowest* table
    confidence on the page, so one doubtful digit is not averaged away."""

    prose = {n: page.mean_confidence for n, page in ocr_pages.items()}
    figures = {
        n: min((table.confidence for table in page.tables), default=page.mean_confidence)
        for n, page in ocr_pages.items()
    }

    def lowered(ref: SourceReference, by: dict[int, float]) -> SourceReference:
        if ref.page_number not in by:
            return ref
        return replace(ref, confidence=min(ref.confidence, by[ref.page_number]))

    result.statement_line_items = [
        replace(item, source=lowered(item.source, figures))
        for item in result.statement_line_items
    ]
    result.risk_factors = [
        replace(item, source=lowered(item.source, prose)) for item in result.risk_factors
    ]
    result.notes = [replace(item, source=lowered(item.source, prose)) for item in result.notes]
    result.management_discussion = [
        lowered(ref, prose) for ref in result.management_discussion
    ]
    result.sections = [
        replace(section, references=[lowered(ref, prose) for ref in section.references])
        for section in result.sections
    ]
    for item in result.industry_evidence:
        page = item.get("page_number")
        if isinstance(page, int) and page in prose:
            item["confidence"] = min(float(str(item["confidence"])), prose[page])


def _ocr_warnings(ocr_pages: dict[int, OcrPage]) -> list[str]:
    warnings = []
    for number, page in sorted(ocr_pages.items()):
        note = (
            f"Page {number} is a scan and was read by OCR (mean confidence "
            f"{page.mean_confidence:.0%}"
        )
        if page.low_confidence_words:
            note += f"; {page.low_confidence_words} words below {LOW_CONFIDENCE}%"
        warnings.append(note + "). Check its figures against the page.")
    return warnings


def _chart_warnings(charts: list[Chart]) -> list[str]:
    unread = sorted(
        {chart.locator.page for chart in charts if chart.values_from == "not_read"}  # type: ignore[union-attr]
    )
    if not unread:
        return []
    return [
        f"Charts on pages {', '.join(map(str, unread))} print no values; their values were not "
        "read (they are never estimated from the drawing)."
    ]


class PdfProcessor(DocumentProcessor):
    name = "pdf"
    version = "1.3"
    media_type = "application/pdf"
    extensions = (".pdf",)

    def sniff(self, head: bytes) -> bool:
        return head.lstrip()[:5] == b"%PDF-"

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        try:
            pdf = PDFExtractor(ocr_fallback=False).extract(path)
        except (PDFExtractionError, ValueError, FileNotFoundError) as error:
            raise ProcessingError(str(error)) from error

        scanned = [p.page_number for p in pdf.pages if len(p.text.strip()) < MIN_TEXT_CHARS]
        ocr_pages: dict[int, OcrPage] = {}
        extra_warnings: list[str] = []
        if scanned and tesseract_available():
            for number in scanned:
                ocr_pages[number] = ocr_pdf_page(str(path), number)
            pdf = ExtractedPDF(
                pdf.path,
                pdf.page_count,
                [
                    ExtractedPage(
                        page.page_number,
                        ocr_pages[page.page_number].text,
                        ocr_pages[page.page_number].extracted_tables,
                    )
                    if page.page_number in ocr_pages
                    else page
                    for page in pdf.pages
                ],
                pdf.metadata,
            )
        elif scanned:
            extra_warnings.append(
                f"Pages {', '.join(map(str, scanned))} have no text layer (scans), and OCR is "
                "not installed on this server (Tesseract), so their content was not read."
            )

        result = DocumentIntelligenceService().interpret(pdf)
        # ``path`` may be a temporary copy; citations must name the file the analyst uploaded.
        result.file_name = file_name
        for item in result.industry_evidence:
            item["source"] = file_name
        _apply_ocr_confidence(result, ocr_pages)
        result.warnings = [*_ocr_warnings(ocr_pages), *extra_warnings, *result.warnings]
        extraction = pdf_extraction(
            pdf, document_id, file_name, self.name, self.version, ocr_pages
        )
        charts = [
            chart
            for number, found in sorted(pdf_charts(path).items())
            if number not in ocr_pages
            for chart in found
        ]
        extraction = extraction.model_copy(
            update={
                "charts": charts,
                "warnings": [*_ocr_warnings(ocr_pages), *extra_warnings, *_chart_warnings(charts)],
            }
        )
        return ProcessorOutput(
            result=result,
            page_count=pdf.page_count,
            extraction=extraction,
            pages=[(page.page_number, page.text) for page in pdf.pages],
        )


# ---------------------------------------------------------------------------
# Images (scans, photos and screenshots of documents)
# ---------------------------------------------------------------------------

_IMAGE_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)


class ImageProcessor(DocumentProcessor):
    """Images are read entirely by OCR. What is read is text, tables and figures, each with
    its frame and region; a picture's *visual* content (charts, photographs) is not
    interpreted here."""

    name = "image"
    version = "1.0"
    media_type = "image/png"
    extensions = (".png", ".jpg", ".jpeg", ".tif", ".tiff")

    def sniff(self, head: bytes) -> bool:
        return any(head.startswith(magic) for magic, _ in _IMAGE_TYPES)

    def media_type_for(self, head: bytes) -> str:
        return next((kind for magic, kind in _IMAGE_TYPES if head.startswith(magic)), "image/png")

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        if not tesseract_available():
            raise ProcessingError(
                "Images are read with OCR, which is not installed on this server (Tesseract). "
                "Ask your administrator to install it, then upload the image again."
            )
        from PIL import Image, UnidentifiedImageError

        try:
            frames = ocr_image_frames(str(path))
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
            raise ProcessingError(f"Unable to read the image: {error}") from error

        ocr_pages = {page.number: page for page in frames}
        pdf_like = ExtractedPDF(
            path,
            len(frames),
            [ExtractedPage(page.number, page.text, page.extracted_tables) for page in frames],
        )
        result = DocumentIntelligenceService().interpret(pdf_like)
        result.file_name = file_name
        for item in result.industry_evidence:
            item["source"] = file_name
        _apply_ocr_confidence(result, ocr_pages)
        warnings = _ocr_warnings(ocr_pages)
        if not any(page.word_count for page in frames):
            warnings.append("No text was found in the image.")
        result.warnings = [*warnings, *result.warnings]
        tables: list[Table] = []
        for page in frames:
            tables.extend(_renumber(page.tables, len(tables)))
        extraction = ProcessedDocument(
            document_id=document_id,
            file_name=file_name,
            format="image",
            processor=self.name,
            processor_version=self.version,
            page_count=len(frames),
            text_blocks=[block for page in frames for block in page.text_blocks],
            tables=tables,
            ocr=_ocr_summary(ocr_pages),
            warnings=warnings,
        )
        return ProcessorOutput(
            result=result,
            page_count=len(frames),
            extraction=extraction,
            pages=[(page.number, page.text) for page in frames],
        )


# ---------------------------------------------------------------------------
# Spreadsheets
# ---------------------------------------------------------------------------


def _spreadsheet_output(read: SpreadsheetResult, file_name: str) -> ProcessorOutput:
    document = read.document
    sheets = len(document.sheets)
    result = DocumentIntelligenceResult(
        file_name=file_name,
        page_count=sheets,
        warnings=[
            *document.warnings,
            "Spreadsheet figures are kept cell by cell with their sheet and range (see the "
            "document's extraction); they are not read as page-cited statement lines.",
        ],
    )
    return ProcessorOutput(result=result, page_count=sheets, extraction=document, pages=read.pages)


class XlsxProcessor(DocumentProcessor):
    name = "xlsx"
    version = "1.0"
    media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    extensions = (".xlsx", ".xlsm")

    def sniff(self, head: bytes) -> bool:
        return head[:4] == b"PK\x03\x04"

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        try:
            read = read_xlsx(path, document_id, file_name, self.version)
        except SpreadsheetError as error:
            raise ProcessingError(str(error)) from error
        return _spreadsheet_output(read, file_name)


class XlsProcessor(DocumentProcessor):
    name = "xls"
    version = "1.0"
    media_type = "application/vnd.ms-excel"
    extensions = (".xls",)

    def sniff(self, head: bytes) -> bool:
        return head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        try:
            read = read_xls(path, document_id, file_name, self.version)
        except SpreadsheetError as error:
            raise ProcessingError(str(error)) from error
        return _spreadsheet_output(read, file_name)


class CsvProcessor(DocumentProcessor):
    name = "csv"
    version = "1.0"
    media_type = "text/csv"
    extensions = (".csv",)

    def sniff(self, head: bytes) -> bool:
        # No magic number: accept text (no NUL bytes outside UTF-16) that is not another format.
        if not head or head[:5] == b"%PDF-" or head[:4] == b"PK\x03\x04":
            return False
        return b"\x00" not in head or head[:2] in (b"\xff\xfe", b"\xfe\xff")

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        try:
            read = read_csv(path, document_id, file_name, self.version)
        except (SpreadsheetError, UnicodeError, OSError) as error:
            raise ProcessingError(str(error)) from error
        return _spreadsheet_output(read, file_name)


# ---------------------------------------------------------------------------
# Presentations
# ---------------------------------------------------------------------------


class PptxProcessor(DocumentProcessor):
    """Slides are read like pages: the narrative report cites slide numbers as page numbers."""

    name = "pptx"
    version = "1.0"
    media_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    extensions = (".pptx",)

    def sniff(self, head: bytes) -> bool:
        return head[:4] == b"PK\x03\x04"

    def process(self, path: Path, file_name: str, document_id: str) -> ProcessorOutput:
        try:
            read = read_pptx(path, document_id, file_name, self.version)
        except PresentationError as error:
            raise ProcessingError(str(error)) from error
        pdf_like = ExtractedPDF(
            path,
            read.document.page_count,
            [
                ExtractedPage(
                    number,
                    text,
                    [ExtractedTable(number, read.table_rows[number])]
                    if number in read.table_rows
                    else [],
                )
                for number, text in read.pages
            ],
        )
        result = DocumentIntelligenceService().interpret(pdf_like)
        result.file_name = file_name
        for item in result.industry_evidence:
            item["source"] = file_name
        result.warnings = [
            "Page numbers in this report are slide numbers.",
            *read.document.warnings,
            *result.warnings,
        ]
        return ProcessorOutput(
            result=result,
            page_count=read.document.page_count,
            extraction=read.document,
            pages=read.pages,
        )


PROCESSORS: tuple[DocumentProcessor, ...] = (
    PdfProcessor(),
    PptxProcessor(),
    XlsxProcessor(),
    XlsProcessor(),
    CsvProcessor(),
    ImageProcessor(),
)


def processor_for(file_name: str, head: bytes) -> DocumentProcessor | None:
    """The processor for an upload, decided by its content, not by what the client claims.

    The extension must agree with the content, so a renamed file is refused rather than
    processed as the wrong format.
    """

    suffix = Path(file_name).suffix.lower()
    for processor in PROCESSORS:
        if suffix in processor.extensions and processor.sniff(head):
            return processor
    return None


def processor_named(name: str | None) -> DocumentProcessor | None:
    return next((p for p in PROCESSORS if p.name == name), None)


def supported_extensions() -> list[str]:
    return sorted({extension for p in PROCESSORS for extension in p.extensions})


__all__ = [
    "PROCESSORS",
    "CsvProcessor",
    "DocumentProcessor",
    "ImageProcessor",
    "PdfProcessor",
    "PptxProcessor",
    "ProcessingError",
    "ProcessorOutput",
    "XlsProcessor",
    "XlsxProcessor",
    "pdf_extraction",
    "processor_for",
    "processor_named",
    "supported_extensions",
]
