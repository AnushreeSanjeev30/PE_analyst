"""PowerPoint (.pptx) reading: slide text, tables, native charts and speaker notes.

Each element keeps its slide, shape name and box (``SlideLocator``). Native charts are read
from the data embedded in the presentation (python-pptx), so their values are the figures the
chart was drawn from, not estimates. Pictures on slides are counted and reported, not
interpreted (advanced visual interpretation is deferred).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .charts import ChartKind
from .extraction import (
    BoundingBox,
    Cell,
    Chart,
    ChartSeries,
    ProcessedDocument,
    SlideLocator,
    Table,
    TextBlock,
)
from .structure import parse_cell_number

EMU_PER_POINT = 12700


class PresentationError(ValueError):
    """The file cannot be read as a presentation."""


@dataclass(slots=True)
class PresentationResult:
    document: ProcessedDocument
    # (slide number, text) for classification and the narrative report.
    pages: list[tuple[int, str]] = field(default_factory=list)
    # Table rows per slide, for the narrative report.
    table_rows: dict[int, list[list[str | None]]] = field(default_factory=dict)


def _bbox(shape: Any) -> BoundingBox | None:
    if shape.left is None or shape.top is None or shape.width is None or shape.height is None:
        return None
    x0, y0 = shape.left / EMU_PER_POINT, shape.top / EMU_PER_POINT
    return BoundingBox(
        x0=round(x0, 1),
        y0=round(y0, 1),
        x1=round(x0 + shape.width / EMU_PER_POINT, 1),
        y1=round(y0 + shape.height / EMU_PER_POINT, 1),
        unit="pt",
    )


def _shapes(shapes: Any) -> Iterator[Any]:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shapes(shape.shapes)
        else:
            yield shape


def _chart_kind(chart_type: Any) -> ChartKind:
    name = str(getattr(chart_type, "name", chart_type)).upper()
    for marker, kind in (
        ("DOUGHNUT", "pie"),
        ("PIE", "pie"),
        ("XY_SCATTER", "scatter"),
        ("BUBBLE", "scatter"),
        ("COLUMN", "column"),
        ("BAR", "bar"),
        ("LINE", "line"),
        ("AREA", "area"),
    ):
        if marker in name:
            return kind  # type: ignore[return-value]
    return "other"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    return parse_cell_number(str(value))


def _category(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_pptx(path: Path, document_id: str, file_name: str, version: str) -> PresentationResult:
    try:
        from pptx import Presentation
        from pptx.exc import PackageNotFoundError
    except ImportError as error:  # pragma: no cover - a declared dependency
        raise PresentationError("python-pptx is required to read presentations") from error
    try:
        deck = Presentation(str(path))
    except (PackageNotFoundError, KeyError, ValueError, OSError) as error:
        raise PresentationError(
            "The file is not a readable PowerPoint presentation (.pptx). If it is "
            "password-protected or an old .ppt file, save it as .pptx and upload it again."
        ) from error
    except Exception as error:  # noqa: BLE001 - the zip/XML layers raise many types
        raise PresentationError(f"Unable to read presentation: {error}") from error

    blocks: list[TextBlock] = []
    tables: list[Table] = []
    charts: list[Chart] = []
    pages: list[tuple[int, str]] = []
    table_rows: dict[int, list[list[str | None]]] = {}
    pictures: list[int] = []
    for number, slide in enumerate(deck.slides, start=1):
        texts: list[str] = []
        for shape in _shapes(slide.shapes):
            locator = SlideLocator(slide=number, shape=shape.name, bbox=_bbox(shape))
            if getattr(shape, "has_chart", False) and shape.has_chart:
                chart = _chart(shape.chart, locator, f"c{len(charts) + 1}")
                if chart is not None:
                    charts.append(chart)
                    if chart.title:
                        texts.append(chart.title)
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                cells = [
                    Cell(
                        row=r, column=c, text=text, number=parse_cell_number(text), locator=locator
                    )
                    for r, row in enumerate(rows)
                    for c, text in enumerate(row)
                    if text
                ]
                if cells:
                    tables.append(
                        Table(
                            id=f"t{len(tables) + 1}",
                            locator=locator,
                            method="pptx_table",
                            n_rows=len(rows),
                            n_columns=max(len(row) for row in rows),
                            cells=cells,
                        )
                    )
                    table_rows.setdefault(number, []).extend(
                        [[text or None for text in row] for row in rows]
                    )
                    texts.extend("  ".join(row) for row in rows)
                continue
            if shape.shape_type is not None and "PICTURE" in str(shape.shape_type):
                pictures.append(number)
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    blocks.append(
                        TextBlock(text=text, locator=locator, method="pptx_text", confidence=1.0)
                    )
                    texts.append(text)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            text = notes.text.strip() if notes is not None else ""
            if text:
                blocks.append(
                    TextBlock(
                        text=text,
                        locator=SlideLocator(slide=number, shape="notes"),
                        method="pptx_text",
                        confidence=1.0,
                    )
                )
                texts.append(text)
        pages.append((number, "\n".join(texts)))

    warnings: list[str] = []
    if pictures:
        slides = sorted(set(pictures))
        warnings.append(
            f"{len(pictures)} {'picture' if len(pictures) == 1 else 'pictures'} "
            f"(on {'slide' if len(slides) == 1 else 'slides'} {', '.join(map(str, slides))}) "
            f"{'was' if len(pictures) == 1 else 'were'} not interpreted. Charts pasted as "
            "pictures are not read; check them on the slide."
        )
    if not deck.slides:
        warnings.append("The presentation has no slides.")
    document = ProcessedDocument(
        document_id=document_id,
        file_name=file_name,
        format="pptx",
        processor="pptx",
        processor_version=version,
        page_count=len(deck.slides),
        text_blocks=blocks,
        tables=tables,
        charts=charts,
        warnings=warnings,
    )
    return PresentationResult(document=document, pages=pages, table_rows=table_rows)


def _chart(chart: Any, locator: SlideLocator, chart_id: str) -> Chart | None:
    title: str | None = None
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            title = chart.chart_title.text_frame.text.strip() or None
    except (AttributeError, KeyError):
        title = None
    categories: list[str] = []
    series: list[ChartSeries] = []
    try:
        plots = list(chart.plots)
    except (AttributeError, KeyError, ValueError):
        return None
    for plot in plots:
        if not categories:
            try:
                categories = [_category(c) for c in plot.categories]
            except (AttributeError, KeyError, ValueError, TypeError):
                categories = []
        for item in plot.series:
            try:
                values = [_number(v) for v in item.values]
            except (AttributeError, KeyError, ValueError, TypeError):
                values = []
            series.append(ChartSeries(name=(item.name or None), values=values))
    if not series:
        return None
    try:
        kind = _chart_kind(chart.chart_type)
    except (AttributeError, KeyError, ValueError, NotImplementedError):
        kind = "other"
    return Chart(
        id=chart_id,
        kind=kind,
        title=title,
        locator=locator,
        method="pptx_chart",
        categories=categories,
        series=series,
        values_from="embedded_data",
        confidence=1.0,
    )


__all__ = ["PresentationError", "PresentationResult", "read_pptx"]
