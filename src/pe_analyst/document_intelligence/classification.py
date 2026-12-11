"""Deterministic document classification: what kind of deal document is this?

The type decides the default extraction route. It does not replace table-level detection
inside the document: a CIM usually contains historical financials *and* management's adjusted
EBITDA schedule, so types that score well but lose are kept under ``also_contains``.

Rules are phrases matched in three places, strongest first:

* ``title``: the first few pages, where a document says what it is;
* ``body``: anywhere in the text;
* ``file_name``: the uploaded name, split into words.

A type's confidence combines its matched rules as independent signals,
``1 - prod(1 - weight)``. Below ``MIN_CONFIDENCE`` the document is ``other``. Every match is
kept as a signal, so the analyst can see why a type was chosen and override it.

An LLM fallback for documents the rules leave as ``other`` is a later addition. Its result
will be stored with ``classification_method = "llm"`` so it is never mistaken for a rule match.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

CLASSIFIER_VERSION = "rules-1"

DOCUMENT_TYPES = (
    "cim",
    "annual_report",
    "audited_financials",
    "historical_financials",
    "management_accounts",
    "management_adjustment_schedule",
    "management_presentation",
    "financial_model",
    "customer_data",
    "legal_contract",
    "other",
)

TITLE_PAGES = 3
MIN_CONFIDENCE = 0.35
ALSO_CONTAINS_CONFIDENCE = 0.5

Where = Literal["title", "body", "file_name"]


@dataclass(frozen=True, slots=True)
class Rule:
    document_type: str
    where: Where
    weight: float
    # Every phrase must appear (on the same page for title/body rules).
    phrases: tuple[str, ...]


def _r(document_type: str, where: Where, weight: float, *phrases: str) -> Rule:
    return Rule(document_type, where, weight, phrases)


RULES: tuple[Rule, ...] = (
    # Confidential information memorandum
    _r("cim", "title", 0.9, "confidential information memorandum"),
    _r("cim", "title", 0.8, "information memorandum"),
    _r("cim", "body", 0.5, "information memorandum"),
    _r("cim", "body", 0.35, "investment highlights"),
    _r("cim", "file_name", 0.6, "cim"),
    _r("cim", "file_name", 0.45, "memorandum"),
    # Annual report / 10-K
    _r("annual_report", "title", 0.9, "form 10-k"),
    _r("annual_report", "title", 0.8, "annual report"),
    _r("annual_report", "file_name", 0.5, "annual", "report"),
    _r("annual_report", "file_name", 0.5, "10k"),
    # Audited financial statements
    # An audit opinion is decisive: it must outweigh the statement headings below, which audited
    # accounts also contain.
    _r("audited_financials", "body", 0.75, "independent auditor's report"),
    _r("audited_financials", "body", 0.75, "independent auditors' report"),
    _r(
        "audited_financials", "body", 0.75,
        "report of independent registered public accounting firm",
    ),
    _r("audited_financials", "body", 0.5, "present fairly, in all material respects"),
    _r("audited_financials", "file_name", 0.5, "audited"),
    _r("audited_financials", "file_name", 0.4, "accounts"),
    # Historical financial statements without an audit opinion (often a workbook)
    _r("historical_financials", "body", 0.3, "income statement"),
    _r("historical_financials", "body", 0.3, "profit and loss"),
    _r("historical_financials", "body", 0.3, "p&l"),
    _r("historical_financials", "body", 0.3, "balance sheet"),
    _r("historical_financials", "body", 0.3, "cash flow"),
    _r("historical_financials", "file_name", 0.5, "financials"),
    _r("historical_financials", "file_name", 0.4, "financial", "statements"),
    # Management accounts
    _r("management_accounts", "title", 0.8, "management accounts"),
    _r("management_accounts", "body", 0.5, "management accounts"),
    _r("management_accounts", "body", 0.6, "monthly management report"),
    _r("management_accounts", "body", 0.3, "unaudited"),
    _r("management_accounts", "file_name", 0.5, "management", "accounts"),
    # Management's adjusted EBITDA schedule (often a page inside a CIM)
    _r("management_adjustment_schedule", "title", 0.85, "adjusted ebitda", "reconciliation"),
    _r("management_adjustment_schedule", "body", 0.6, "adjusted ebitda", "reconciliation"),
    _r("management_adjustment_schedule", "body", 0.55, "adjusted ebitda", "add-back"),
    _r("management_adjustment_schedule", "body", 0.55, "adjusted ebitda", "addback"),
    _r("management_adjustment_schedule", "body", 0.5, "ebitda", "normalisation"),
    _r("management_adjustment_schedule", "body", 0.5, "ebitda", "normalization"),
    _r("management_adjustment_schedule", "file_name", 0.6, "ebitda", "bridge"),
    _r("management_adjustment_schedule", "file_name", 0.6, "ebitda", "reconciliation"),
    _r("management_adjustment_schedule", "file_name", 0.5, "adjusted", "ebitda"),
    # Management presentation
    _r("management_presentation", "title", 0.85, "management presentation"),
    _r("management_presentation", "body", 0.4, "management presentation"),
    _r("management_presentation", "file_name", 0.5, "management", "presentation"),
    _r("management_presentation", "file_name", 0.35, "presentation"),
    # Financial models
    _r("financial_model", "file_name", 0.5, "model"),
    _r("financial_model", "title", 0.4, "assumptions"),
    _r("financial_model", "body", 0.5, "sources and uses"),
    _r("financial_model", "body", 0.4, "discounted cash flow"),
    _r("financial_model", "body", 0.35, "dcf"),
    _r("financial_model", "body", 0.35, "lbo"),
    # Customer data
    _r("customer_data", "file_name", 0.5, "customer"),
    _r("customer_data", "file_name", 0.5, "customers"),
    _r("customer_data", "body", 0.6, "customer concentration"),
    _r("customer_data", "body", 0.6, "revenue by customer"),
    _r("customer_data", "body", 0.55, "top 10 customers"),
    _r("customer_data", "body", 0.55, "top ten customers"),
    # Legal agreements
    _r("legal_contract", "body", 0.6, "in witness whereof"),
    _r("legal_contract", "body", 0.45, "this agreement"),
    _r("legal_contract", "body", 0.35, "governing law"),
    _r("legal_contract", "file_name", 0.5, "agreement"),
    _r("legal_contract", "file_name", 0.5, "contract"),
)


@dataclass(frozen=True, slots=True)
class Signal:
    document_type: str
    phrases: tuple[str, ...]
    where: str  # "page 3", "file name"
    weight: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.document_type,
            "matched": " + ".join(self.phrases),
            "where": self.where,
            "weight": self.weight,
        }


@dataclass(frozen=True, slots=True)
class Classification:
    document_type: str
    confidence: float
    signals: list[Signal] = field(default_factory=list)
    # Other types that scored well enough to be worth looking for inside this document.
    also_contains: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "classifier": CLASSIFIER_VERSION,
            "confidence": round(self.confidence, 3),
            "also_contains": self.also_contains,
            "scores": {name: round(score, 3) for name, score in self.scores.items()},
            "signals": [signal.as_dict() for signal in self.signals],
        }


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'")
    text = re.sub(r"[‐-―]", "-", text)
    return re.sub(r"\s+", " ", text)


def _file_words(file_name: str) -> set[str]:
    stem = file_name.rsplit(".", 1)[0].lower()
    words = set(re.split(r"[^a-z0-9]+", stem))
    # "10-K" and "10_k" both mean 10k.
    words |= {"10k"} if re.search(r"10[\W_]?k\b", stem) else set()
    return words - {""}


def classify(pages: Iterable[tuple[int, str]], file_name: str) -> Classification:
    """Classify from ``(page_number, text)`` pairs and the uploaded file name."""

    normalized = [(number, _normalize(text)) for number, text in pages]
    words = _file_words(file_name)

    signals: list[Signal] = []
    for rule in RULES:
        if rule.where == "file_name":
            if all(phrase in words for phrase in rule.phrases):
                signals.append(Signal(rule.document_type, rule.phrases, "file name", rule.weight))
            continue
        candidates = normalized[:TITLE_PAGES] if rule.where == "title" else normalized
        for number, text in candidates:
            if all(phrase in text for phrase in rule.phrases):
                signals.append(
                    Signal(rule.document_type, rule.phrases, f"page {number}", rule.weight)
                )
                break  # one match per rule is enough evidence

    remaining: dict[str, float] = {}
    for signal in signals:
        remaining[signal.document_type] = remaining.get(signal.document_type, 1.0) * (
            1.0 - signal.weight
        )
    scores = {name: 1.0 - left for name, left in remaining.items()}

    if not scores or max(scores.values()) < MIN_CONFIDENCE:
        return Classification("other", 0.0, signals, [], scores)
    # Ties go to the type listed first in DOCUMENT_TYPES (the broader document).
    best = max(scores, key=lambda name: (scores[name], -DOCUMENT_TYPES.index(name)))
    also = sorted(
        (
            name
            for name, score in scores.items()
            if name != best and score >= ALSO_CONTAINS_CONFIDENCE
        ),
        key=lambda name: -scores[name],
    )
    return Classification(best, scores[best], signals, also, scores)


__all__ = [
    "CLASSIFIER_VERSION",
    "DOCUMENT_TYPES",
    "Classification",
    "Signal",
    "classify",
]
