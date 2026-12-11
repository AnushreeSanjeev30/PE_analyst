"""The canonical financial metrics, and how a row label maps to one.

Matching is exact on the normalized label (``financial_mapping.normalize_label``), never a
substring: "Revenue growth" and "Revenue per employee" are not revenue. The synonyms reuse the
existing statement mapper's lists, with one deliberate change: **adjusted EBITDA is its own
metric**. Management's adjusted figure is never treated as, or compared with, reported EBITDA.
"""

from __future__ import annotations

from pe_analyst.document_intelligence.financial_mapping import FIELD_SYNONYMS, normalize_label

_SYNONYMS: dict[str, tuple[str, ...]] = {
    **{name: synonyms for name, synonyms in FIELD_SYNONYMS.items() if name != "ebitda"},
    "ebitda": ("ebitda", "reported ebitda", "ebitda (reported)"),
    "adjusted_ebitda": (
        "adjusted ebitda",
        "normalised ebitda",
        "normalized ebitda",
        "pro forma ebitda",
        "management adjusted ebitda",
    ),
    "gross_profit": ("gross profit",),
    "depreciation_amortization": (
        "depreciation and amortization",
        "depreciation & amortization",
        "depreciation and amortisation",
        "depreciation & amortisation",
    ),
    "operating_expenses": ("total operating expenses", "operating expenses"),
    "cash": ("cash and cash equivalents", "cash"),
    "total_liabilities": ("total liabilities",),
    "long_term_debt": ("long-term debt", "long term debt", "term loan"),
}
_SYNONYMS["capital_expenditure"] = (
    *_SYNONYMS["capital_expenditure"],
    "capital expenditure",
    "capex",
)

METRICS: tuple[str, ...] = tuple(_SYNONYMS)

LABELS: dict[str, str] = {
    "revenue": "Revenue",
    "cost_of_goods_sold": "Cost of sales",
    "gross_profit": "Gross profit",
    "operating_expenses": "Operating expenses",
    "ebitda": "EBITDA",
    "adjusted_ebitda": "Adjusted EBITDA (management)",
    "depreciation_amortization": "Depreciation and amortization",
    "ebit": "Operating income (EBIT)",
    "interest_expense": "Interest expense",
    "net_income": "Net income",
    "operating_cash_flow": "Operating cash flow",
    "capital_expenditure": "Capital expenditure",
    "total_assets": "Total assets",
    "current_assets": "Current assets",
    "inventory": "Inventory",
    "cash": "Cash",
    "current_liabilities": "Current liabilities",
    "total_liabilities": "Total liabilities",
    "total_debt": "Total debt",
    "long_term_debt": "Long-term debt",
    "shareholders_equity": "Shareholders' equity",
}

# Reported as positives in some documents and negatives in others ("(600)", "-600,000").
# Their canonical value is the magnitude; the as-written sign stays in reported_value.
EXPENSE_METRICS = frozenset(
    {
        "cost_of_goods_sold",
        "operating_expenses",
        "interest_expense",
        "capital_expenditure",
        "depreciation_amortization",
    }
)

_LOOKUP: dict[str, str] = {
    normalize_label(synonym): metric
    for metric, synonyms in _SYNONYMS.items()
    for synonym in synonyms
}


def metric_for(label: str) -> str | None:
    """The canonical metric a row label names, or None."""

    return _LOOKUP.get(normalize_label(label))


def label_for(metric: str) -> str:
    return LABELS.get(metric, metric.replace("_", " ").capitalize())


__all__ = ["EXPENSE_METRICS", "LABELS", "METRICS", "label_for", "metric_for"]
