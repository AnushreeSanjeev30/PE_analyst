"""Reading structure out of tables, shared by the spreadsheet, CSV and OCR readers.

Nothing here decides what a number *means*. It records what the file itself says: a column
header that reads as a period, a stated unit or currency, a row labelled as a total. Phase 3
turns these hints into canonical periods, units and bases. A hint that is not stated stays
``None``; nothing is assumed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from .service import parse_numeric_value

Scale = Literal["ones", "thousands", "millions", "billions"]
PeriodType = Literal["FY", "Q", "M", "H", "YTD", "LTM"]
Basis = Literal["actual", "projected", "budget", "ltm"]

# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

_CURRENCY_SYMBOLS = "$€£¥₹"
_DASHES = "−–—"  # minus sign, en dash, em dash


def parse_cell_number(text: str, *, decimal_comma: bool = False) -> float | None:
    """A number written in a cell, or None. Handles currency symbols, thousands separators,
    accounting parentheses, a unicode minus, and (when told) a decimal comma. Units are never
    applied: "1,234" in a "$ in thousands" table is still 1234.0 here."""

    cleaned = text.strip()
    if not cleaned:
        return None
    for dash in _DASHES:
        if cleaned.startswith(dash):
            cleaned = "-" + cleaned[1:]
    for symbol in _CURRENCY_SYMBOLS:
        cleaned = cleaned.replace(symbol, "")
    cleaned = re.sub(r"\b(USD|EUR|GBP|CHF|JPY|INR|CAD|AUD)\b", "", cleaned).strip()
    cleaned = re.sub(r"^-\s+", "-", cleaned)
    if decimal_comma:
        cleaned = cleaned.replace(".", "").replace(" ", "").replace(",", ".")
    elif _EUROPEAN_NUMBER.match(cleaned):
        # "1.234,56" read with a decimal point would silently become 1.23456. Refuse rather
        # than guess; the caller decides the file's convention and passes decimal_comma.
        return None
    return parse_numeric_value(cleaned)


_EUROPEAN_NUMBER = re.compile(r"^\(?-?\d{1,3}(\.\d{3})+,\d+\)?$")


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}

_BASIS_WORDS: tuple[tuple[str, Basis], ...] = (
    (r"\b(ltm|ttm)\b", "ltm"),
    (r"\b(budget|bud)\b", "budget"),
    (r"\b(forecast|fcst|fcast|estimated?|est|projected|projection|proj|plan)\b", "projected"),
    (r"\b(actuals?|act|audited|historical)\b", "actual"),
)
# A single letter straight after a year: 2024A, FY24E, 2025F, 2025B, 2026P.
_BASIS_SUFFIX: dict[str, Basis] = {"a": "actual", "e": "projected", "f": "projected",
                                   "p": "projected", "b": "budget"}


@dataclass(frozen=True, slots=True)
class PeriodHint:
    label: str
    period_type: PeriodType
    basis: Basis | None


def _year(token: str) -> int | None:
    value = int(token)
    if len(token) == 2:
        value += 2000
    return value if 1980 <= value <= 2100 else None


def _basis_from_words(text: str) -> Basis | None:
    for pattern, basis in _BASIS_WORDS:
        if re.search(pattern, text):
            return basis
    return None


def detect_period(value: object) -> PeriodHint | None:
    """Read a column header as a period, if it is one. Dates are handled per table
    (``periods_from_dates``), since a single date cannot say if it is a month or a year end."""

    if not isinstance(value, str):
        return None
    text = " ".join(value.lower().replace("’", "'").split())
    if not text or len(text) > 40:
        return None
    words_basis = _basis_from_words(text)

    match = re.search(r"\b(ltm|ttm)\b", text)
    if match:
        stated = re.search(r"(\d{4})", text)
        return PeriodHint(f"LTM {stated.group(1)}" if stated else "LTM", "LTM", "ltm")

    match = re.search(r"\bytd\b", text)
    if match:
        stated = re.search(r"(\d{4})", text)
        return PeriodHint(f"YTD {stated.group(1)}" if stated else "YTD", "YTD", words_basis)

    match = re.search(r"\bq([1-4])\s*(?:fy)?\s*'?(\d{4}|\d{2})\b", text) or re.search(
        r"\b(\d{4})\s*q([1-4])\b", text
    )
    if match:
        a, b = match.groups()
        quarter, year_token = (a, b) if len(a) == 1 else (b, a)
        year = _year(year_token)
        if year:
            return PeriodHint(f"Q{quarter} {year}", "Q", words_basis)

    match = re.search(r"\b(?:h([12])\s*'?(\d{4}|\d{2})|([12])h\s*'?(\d{4}|\d{2}))\b", text)
    if match:
        half = match.group(1) or match.group(3)
        year = _year(match.group(2) or match.group(4))
        if year:
            return PeriodHint(f"H{half} {year}", "H", words_basis)

    match = re.search(r"\b([a-z]{3,9})[\s\-'./]*(\d{4}|\d{2})\b", text)
    if match and match.group(1) in _MONTHS:
        year = _year(match.group(2))
        if year:
            return PeriodHint(f"{year}-{_MONTHS[match.group(1)]:02d}", "M", words_basis)

    match = re.fullmatch(
        r"(?:(?:fy|cy)\s*'?(\d{4}|\d{2})|(\d{4}))\s*([aefpb])?"
        r"(?:\s*[-:]?\s*[a-z]+(?:\s+[a-z]+)?)?",
        text,
    ) or re.fullmatch(r"[a-z]+(?:\s+[a-z]+)?\s+(?:fy\s*'?)?(\d{4})()()", text)
    if match:
        token = match.group(1) or match.group(2)
        year = _year(token) if token else None
        if year:
            suffix = match.group(3) if match.lastindex and match.lastindex >= 3 else None
            basis = _BASIS_SUFFIX.get(suffix) if suffix else None
            return PeriodHint(f"FY{year}", "FY", basis or words_basis)
    return None


def periods_from_dates(values: Sequence[date | datetime]) -> list[PeriodHint] | None:
    """Header dates as periods, judged by their spacing: ~1 month apart -> months, ~3 ->
    quarters, ~12 -> fiscal years ending on that date. None when the spacing is irregular."""

    if len(values) < 2:
        return None
    months = [value.year * 12 + value.month for value in values]
    gaps = {later - earlier for earlier, later in zip(months, months[1:], strict=False)}
    if len(gaps) != 1:
        return None
    gap = gaps.pop()
    if gap == 1:
        return [PeriodHint(f"{v.year}-{v.month:02d}", "M", None) for v in values]
    if gap == 3:
        return [PeriodHint(f"Q{(v.month - 1) // 3 + 1} {v.year}", "Q", None) for v in values]
    if gap == 12:
        return [PeriodHint(f"FY{v.year}", "FY", None) for v in values]
    return None


# ---------------------------------------------------------------------------
# Units and currency
# ---------------------------------------------------------------------------

_SCALE_PATTERNS: tuple[tuple[str, Scale], ...] = (
    (r"in\s+billions|\bbn\b|\$\s?b\b|\(b\)", "billions"),
    (r"in\s+millions|\bmillions?\b|\b(?:usd|eur|gbp|\$|€|£)\s?m\b|\$m\b|€m\b|£m\b|\(m\)|\bmm\b",
     "millions"),
    # "000s" only when it is not the tail of a number: "230,000" states no unit.
    (r"in\s+thousands|\bthousands?\b|'000|’000|(?<![\d,.])000s?\b|\(000\)|\$000|€000|£000"
     r"|\bk\b|\$k\b",
     "thousands"),
)
_CURRENCY_CODES = ("USD", "EUR", "GBP", "CHF", "JPY", "INR", "CAD", "AUD")


@dataclass(frozen=True, slots=True)
class UnitStatement:
    scale: Scale | None
    currency: str | None


def detect_units(text: str) -> UnitStatement | None:
    """A unit statement in header or note text ("$ in thousands", "(EUR m)", "£'000").
    The currency is what is written: an ISO code when given, otherwise the symbol, since "$"
    alone does not say which dollar."""

    if len(text) > 200:
        return None
    lower = text.lower()
    scale: Scale | None = None
    for pattern, candidate in _SCALE_PATTERNS:
        if re.search(pattern, lower):
            scale = candidate
            break
    currency = next((code for code in _CURRENCY_CODES if re.search(rf"\b{code}\b", text)), None)
    if currency is None:
        currency = next((symbol for symbol in "$€£¥₹" if symbol in text), None)
    if scale is None:
        return None  # a currency symbol alone is just a formatted number, not a statement
    return UnitStatement(scale, currency)


def units_from_number_format(number_format: str | None) -> UnitStatement | None:
    """What an Excel number format implies. A trailing comma scales the *display*:
    ``#,##0,`` shows 12,345,678 as 12,346. The stored value is unchanged, so this matters
    whenever someone copies "what the sheet shows"."""

    if not number_format or number_format == "General":
        return None
    section = number_format.split(";")[0]
    stripped = re.sub(r'"[^"]*"|\[[^\]]*\]', "", section)
    trailing = re.search(r"0(,+)(?:\s|$|[^0#,.])", stripped + " ")
    scale: Scale | None = None
    if trailing:
        scales: dict[int, Scale] = {1: "thousands", 2: "millions", 3: "billions"}
        scale = scales.get(len(trailing.group(1)))
    currency = None
    bracket = re.search(r"\[\$([^\-\]]+)", section)
    if bracket and bracket.group(1).strip():
        currency = bracket.group(1).strip()
    else:
        quoted = re.search(r'"([$€£¥₹])"', section) or re.search(r"([$€£¥₹])", section)
        if quoted:
            currency = quoted.group(1)
    if scale is None and currency is None:
        return None
    return UnitStatement(scale, currency)


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------

_TOTAL_LABEL = re.compile(r"^\s*(sub[\s-]?total|total|net\s+total|grand\s+total)\b", re.I)
_SUM_FORMULA = re.compile(r"^=\s*SUM\(", re.I)


def is_total_row(label: str | None, formulas: Sequence[str | None] = ()) -> bool:
    if label and _TOTAL_LABEL.search(label):
        return True
    return any(formula and _SUM_FORMULA.search(formula) for formula in formulas)


__all__ = [
    "PeriodHint",
    "UnitStatement",
    "detect_period",
    "detect_units",
    "is_total_row",
    "parse_cell_number",
    "periods_from_dates",
    "units_from_number_format",
]
