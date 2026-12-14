"""Writing amounts the way the source document states them ("$1,050m")."""

from __future__ import annotations

from pe_analyst.evidence.builder import SCALE_FACTOR

_SUFFIX = {"ones": "", "thousands": "k", "millions": "m", "billions": "bn"}
_SYMBOLS = frozenset("$€£¥₹")


def money(value: float | None, scale: str | None = None, currency: str | None = None) -> str:
    """``value`` is in single currency units; it is shown in ``scale`` (default: the largest
    scale that keeps it at or above 1)."""

    if value is None:
        return "n/a"
    if scale is None:
        magnitude = abs(value)
        scale = next(
            (s for s in ("billions", "millions", "thousands") if magnitude >= SCALE_FACTOR[s]),
            "ones",
        )
    shown = value / SCALE_FACTOR[scale]
    digits = 0 if abs(shown) >= 100 or float(shown).is_integer() else 1
    text = f"{abs(shown):,.{digits}f}{_SUFFIX[scale]}"
    if currency in _SYMBOLS:
        text = f"{currency}{text}"
    elif currency:
        text = f"{currency} {text}"
    return f"-{text}" if shown < 0 else text


def percent(value: float | None, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value * 100:.{digits}f}%"


__all__ = ["money", "percent"]
