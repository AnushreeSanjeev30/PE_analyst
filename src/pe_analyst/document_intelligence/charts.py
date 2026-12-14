"""Basic chart detection and extraction: Excel native charts and bar charts drawn in PDFs.

What is read, and from where:

* **Excel charts** (``xl/charts/chart*.xml``): the chart type, title, and each series' name,
  categories and values. Values are read from the cells the chart references (so each value
  keeps its exact cell), falling back to the chart's own saved cache when the cells are
  empty. ``values_from = "embedded_data"``.
* **PDF bar charts** drawn as vector shapes: three or more filled bars on a common baseline.
  Category labels are the words just below each bar; values are the numbers printed just
  above each bar (data labels), ``values_from = "data_labels"``. A bar with no printed
  number has no value: values are **never** measured from bar heights, because a value read
  off a drawing is an estimate, not a figure in the document. A chart with no data labels is
  recorded with ``values_from = "not_read"``.

Charts in raster images (scanned pages, photos, pictures on slides) are not interpreted here;
that is advanced visual interpretation, deferred.
"""

from __future__ import annotations

import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal
from xml.etree import ElementTree

from .extraction import (
    BoundingBox,
    Chart,
    ChartSeries,
    PdfPageLocator,
    SheetRangeLocator,
)
from .structure import parse_cell_number

ChartKind = Literal["bar", "column", "line", "pie", "area", "scatter", "other"]

_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

_PLOT_KINDS: dict[str, ChartKind] = {
    "barChart": "column",
    "bar3DChart": "column",
    "lineChart": "line",
    "line3DChart": "line",
    "pieChart": "pie",
    "pie3DChart": "pie",
    "doughnutChart": "pie",
    "areaChart": "area",
    "area3DChart": "area",
    "scatterChart": "scatter",
}

# Confidence of a value read from a number printed on a chart (its position decides which bar
# it belongs to, which is a layout inference).
DATA_LABEL_CONFIDENCE = 0.8


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

_REF = re.compile(r"^(?:'((?:[^']|'')+)'|([^!]+))!\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?$")


def _col_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _col_letters(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def parse_ref(ref: str) -> tuple[str, list[tuple[int, int]]] | None:
    """``'P&L'!$B$4:$E$4`` -> ("P&L", [(3, 1), (3, 2), (3, 3), (3, 4)]), zero-based, in
    row-major order. None for references this reader does not follow (several areas,
    whole columns, names)."""

    match = _REF.match(ref.strip())
    if not match:
        return None
    sheet = (match.group(1) or "").replace("''", "'") or match.group(2)
    c0, r0 = _col_index(match.group(3)), int(match.group(4)) - 1
    c1 = _col_index(match.group(5)) if match.group(5) else c0
    r1 = int(match.group(6)) - 1 if match.group(6) else r0
    cells = [
        (r, c)
        for r in range(min(r0, r1), max(r0, r1) + 1)
        for c in range(min(c0, c1), max(c0, c1) + 1)
    ]
    return sheet, cells


def _cache(node: ElementTree.Element | None) -> list[str | None]:
    """Points of a ``c:strCache``/``c:numCache`` under ``node``, by index."""

    if node is None:
        return []
    cache = node.find(f".//{_C}strCache")
    if cache is None:
        cache = node.find(f".//{_C}numCache")
    if cache is None:
        return []
    count_node = cache.find(f"{_C}ptCount")
    count = int(count_node.get("val", "0")) if count_node is not None else 0
    points: dict[int, str] = {}
    for point in cache.findall(f"{_C}pt"):
        value = point.find(f"{_C}v")
        if value is not None and value.text is not None:
            points[int(point.get("idx", "0"))] = value.text
    count = max(count, max(points, default=-1) + 1)
    return [points.get(i) for i in range(count)]


def _formula(node: ElementTree.Element | None) -> str | None:
    if node is None:
        return None
    found = node.find(f".//{_C}f")
    return found.text.strip() if found is not None and found.text else None


def _cell_value(
    sheets: dict[str, dict[tuple[int, int], Any]], sheet: str, cell: tuple[int, int]
) -> Any:
    return sheets.get(sheet, {}).get(cell)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        return parse_cell_number(value)
    return None


def _title(chart: ElementTree.Element) -> str | None:
    title = chart.find(f"{_C}chart/{_C}title")
    if title is None:
        return None
    text = "".join(t.text or "" for t in title.iter(f"{_A}t")).strip()
    return text or None


def xlsx_charts(
    path: Path, sheet_cells: dict[str, dict[tuple[int, int], Any]], start_id: int = 0
) -> tuple[list[Chart], list[str]]:
    """The native charts in an .xlsx workbook. ``sheet_cells`` maps sheet name to its cell
    values (zero-based (row, column) -> saved value), as the spreadsheet reader read them."""

    charts: list[Chart] = []
    notes: list[str] = []
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return [], []
    with archive:
        names = sorted(
            (n for n in archive.namelist() if re.fullmatch(r"xl/charts/chart\d+\.xml", n)),
            key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)),  # type: ignore[union-attr]
        )
        for name in names:
            try:
                root = ElementTree.fromstring(archive.read(name))
            except ElementTree.ParseError:
                notes.append(f"A chart ({name}) could not be read.")
                continue
            chart = _xlsx_chart(root, sheet_cells, f"c{start_id + len(charts) + 1}")
            if chart is not None:
                charts.append(chart)
    return charts, notes


def _xlsx_chart(
    root: ElementTree.Element, sheet_cells: dict[str, dict[tuple[int, int], Any]], chart_id: str
) -> Chart | None:
    plot_area = root.find(f"{_C}chart/{_C}plotArea")
    if plot_area is None:
        return None
    kind: ChartKind = "other"
    series: list[ChartSeries] = []
    categories: list[str] = []
    first_locator: SheetRangeLocator | None = None
    for plot in plot_area:
        tag = plot.tag.removeprefix(_C)
        if tag not in _PLOT_KINDS and not tag.endswith("Chart"):
            continue
        if kind == "other":
            kind = _PLOT_KINDS.get(tag, "other")
            if tag.startswith("bar"):
                direction = plot.find(f"{_C}barDir")
                kind = (
                    "bar" if direction is not None and direction.get("val") == "bar" else "column"
                )
        for ser in plot.findall(f"{_C}ser"):
            name = _series_name(ser, sheet_cells)
            cat_node = ser.find(f"{_C}cat")
            if cat_node is None:
                cat_node = ser.find(f"{_C}xVal")
            val_node = ser.find(f"{_C}val")
            if val_node is None:
                val_node = ser.find(f"{_C}yVal")
            cats = _resolved(cat_node, sheet_cells)
            values_raw = _resolved(val_node, sheet_cells)
            values = [_number(v) for v in values_raw]
            if not categories and cats:
                categories = ["" if c is None else _text(c) for c in cats]
            ref = _formula(val_node)
            series.append(ChartSeries(name=name, values=values, source_ref=ref))
            if first_locator is None and ref:
                parsed = parse_ref(ref)
                if parsed:
                    sheet, cells = parsed
                    first_locator = SheetRangeLocator(sheet=sheet, range=_range_text(cells))
    if not series:
        return None
    return Chart(
        id=chart_id,
        kind=kind,
        title=_title(root),
        locator=first_locator or SheetRangeLocator(sheet="(chart)", range="A1"),
        method="xlsx_chart",
        categories=categories,
        series=series,
        values_from="embedded_data",
        confidence=1.0,
    )


def _text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _range_text(cells: list[tuple[int, int]]) -> str:
    first, last = cells[0], cells[-1]
    start = f"{_col_letters(first[1])}{first[0] + 1}"
    end = f"{_col_letters(last[1])}{last[0] + 1}"
    return start if start == end else f"{start}:{end}"


def _resolved(
    node: ElementTree.Element | None, sheet_cells: dict[str, dict[tuple[int, int], Any]]
) -> list[Any]:
    """A series part's values: from the referenced cells, else from the chart's cache."""

    if node is None:
        return []
    cache = _cache(node)
    ref = _formula(node)
    parsed = parse_ref(ref) if ref else None
    if parsed is None:
        return list(cache)
    sheet, cells = parsed
    values = [_cell_value(sheet_cells, sheet, cell) for cell in cells]
    return [
        value if value is not None else (cache[i] if i < len(cache) else None)
        for i, value in enumerate(values)
    ]


def _series_name(
    ser: ElementTree.Element, sheet_cells: dict[str, dict[tuple[int, int], Any]]
) -> str | None:
    tx = ser.find(f"{_C}tx")
    if tx is None:
        return None
    literal = tx.find(f"{_C}v")
    if literal is not None and literal.text:
        return literal.text.strip()
    values = _resolved(tx, sheet_cells)
    text = " ".join(_text(v) for v in values if v not in (None, ""))
    return text or None


def chart_point_cells(series: ChartSeries) -> list[SheetRangeLocator | None]:
    """The cell each value of a spreadsheet chart series came from, when known."""

    parsed = parse_ref(series.source_ref) if series.source_ref else None
    if parsed is None:
        return [None] * len(series.values)
    sheet, cells = parsed
    return [
        SheetRangeLocator(sheet=sheet, range=_range_text([cell])) if i < len(cells) else None
        for i, cell in enumerate(cells[: len(series.values)])
    ] + [None] * max(0, len(series.values) - len(cells))


# ---------------------------------------------------------------------------
# PDF vector bar charts
# ---------------------------------------------------------------------------

MIN_BARS = 3
_LABEL_GAP = 22.0  # points between a bar's baseline and its category label
_VALUE_GAP = 16.0  # points between a bar's top and its data label


def _words_in(
    words: Iterable[dict[str, Any]], x0: float, x1: float, top: float, bottom: float
) -> list[dict[str, Any]]:
    return [
        w
        for w in words
        if top <= w["top"] and w["bottom"] <= bottom and x0 - 2 <= (w["x0"] + w["x1"]) / 2 <= x1 + 2
    ]


def _join(words: list[dict[str, Any]]) -> str:
    return " ".join(w["text"] for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])))


def _color_key(rect: dict[str, Any]) -> str:
    return repr(rect.get("non_stroking_color"))


def page_bar_charts(page: Any, page_number: int, start_id: int = 0) -> list[Chart]:
    """Vertical bar charts on one pdfplumber page."""

    rects = [
        r
        for r in page.rects
        if r.get("fill")
        and r["width"] >= 3
        and r["height"] >= 2
        and r["width"] <= page.width * 0.25
    ]
    by_baseline: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for rect in rects:
        by_baseline[round(rect["bottom"])].append(rect)
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    charts: list[Chart] = []
    for baseline, bars in sorted(by_baseline.items()):
        bars = sorted(bars, key=lambda r: r["x0"])
        heights = {round(b["height"]) for b in bars}
        if len(bars) < MIN_BARS or len(heights) < 2:
            continue  # aligned boxes of equal height are table shading, not a chart
        colors = sorted({_color_key(b) for b in bars})
        # Category label under each bar (or under its cluster, for grouped bars).
        labelled: list[tuple[dict[str, Any], str, float | None]] = []
        for bar in bars:
            label = _join(
                _words_in(words, bar["x0"], bar["x1"], baseline - 1, baseline + _LABEL_GAP)
            )
            value_words = _words_in(
                words, bar["x0"], bar["x1"], bar["top"] - _VALUE_GAP, bar["top"] + 1
            )
            numbers = [parse_cell_number(w["text"]) for w in value_words]
            value = next((n for n in numbers if n is not None), None)
            labelled.append((bar, label, value))
        if len(colors) > 1:
            # Grouped bars: a label sits under the cluster, so take the nearest label below.
            labels_below = [w for w in words if baseline - 1 <= w["top"] <= baseline + _LABEL_GAP]
            labelled = [
                (bar, label or _nearest_label(bar, labels_below), value)
                for bar, label, value in labelled
            ]
        categories: list[str] = []
        for _, label, _ in labelled:
            if label and label not in categories:
                categories.append(label)
        if not categories:
            continue
        series: list[ChartSeries] = []
        for color in colors:
            points = {label: value for bar, label, value in labelled if _color_key(bar) == color}
            series.append(ChartSeries(values=[points.get(c) for c in categories]))
        top = min(b["top"] for b in bars)
        x0 = min(b["x0"] for b in bars)
        x1 = max(b["x1"] for b in bars)
        read = any(v is not None for s in series for v in s.values)
        charts.append(
            Chart(
                id=f"c{start_id + len(charts) + 1}",
                kind="column",
                title=_title_above(words, x0, x1, top - _VALUE_GAP),
                locator=PdfPageLocator(
                    page=page_number,
                    bbox=BoundingBox(
                        x0=round(x0, 1),
                        y0=round(top - _VALUE_GAP, 1),
                        x1=round(x1, 1),
                        y1=round(baseline + _LABEL_GAP, 1),
                        unit="pt",
                    ),
                ),
                method="pdf_chart",
                categories=categories,
                series=series if read else [ChartSeries(values=[None] * len(categories))],
                values_from="data_labels" if read else "not_read",
                confidence=DATA_LABEL_CONFIDENCE if read else 0.0,
            )
        )
    return charts


def _nearest_label(bar: dict[str, Any], words: list[dict[str, Any]]) -> str:
    if not words:
        return ""
    centre = (bar["x0"] + bar["x1"]) / 2
    nearest = min(words, key=lambda w: abs((w["x0"] + w["x1"]) / 2 - centre))
    return str(nearest["text"])


def _title_above(words: list[dict[str, Any]], x0: float, x1: float, top: float) -> str | None:
    """The nearest line of text above the chart (within 80 points) that overlaps it."""

    above = [
        w
        for w in words
        if top - 80 <= w["bottom"] <= top and w["x1"] >= x0 - 100 and w["x0"] <= x1 + 100
    ]
    if not above:
        return None
    line_top = max(round(w["top"]) for w in above)
    return _join([w for w in above if round(w["top"]) == line_top]) or None


def pdf_charts(path: Path) -> dict[int, list[Chart]]:
    """Bar charts on each page of a PDF, by page number. Never raises: a page that cannot be
    analysed simply has no charts."""

    try:
        import pdfplumber
    except ImportError:
        return {}
    found: dict[int, list[Chart]] = {}
    count = 0
    try:
        with pdfplumber.open(path) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                try:
                    charts = page_bar_charts(page, number, count)
                except Exception:  # noqa: BLE001 - chart detection never fails processing
                    continue
                if charts:
                    found[number] = charts
                    count += len(charts)
    except Exception:  # noqa: BLE001
        return found
    return found


__all__ = [
    "DATA_LABEL_CONFIDENCE",
    "chart_point_cells",
    "page_bar_charts",
    "parse_ref",
    "pdf_charts",
    "xlsx_charts",
]
