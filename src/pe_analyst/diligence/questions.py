"""Evidence-grounded questions for management (Phase 8).

Questions are written from the deal's evidence by fixed templates, so every question states
the figures and documents it rests on and nothing else:

* each **open discrepancy**: which documents disagree, by how much, and what to reconcile;
* each **management adjustment** (not rejected): the support a buyer needs for its category
  (an owner's market-rate replacement cost, a lease at market rent, invoices for one-off
  costs, signed contracts for pro forma revenue ...), plus why the documents differ if they do;
* each **red flag** not dismissed that the two sources above do not already cover.

``generate`` only *adds* questions it has not created before (by signature): an analyst's
edits, status and answers are never overwritten. Questions whose evidence has since gone
(the discrepancy was resolved, the flag dismissed) are marked ``stale`` in responses, never
deleted. Analysts can add their own questions.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import ManagementQuestionModel
from pe_analyst.document_intelligence.schemas import display_name
from pe_analyst.evidence.bridge import BridgeItem, PeriodBridge
from pe_analyst.evidence.builder import SCALE_FACTOR
from pe_analyst.evidence.metrics import label_for

from .context import DealContext
from .flags import RedFlag, evaluate
from .formatting import money, percent

QUESTION_STATUSES = ("draft", "ready", "sent", "answered", "closed", "dismissed")
PRIORITIES = ("high", "medium", "low")
TOPICS = (
    "revenue",
    "earnings",
    "adjustments",
    "cash",
    "debt",
    "customers",
    "data",
    "other",
)
# Flags whose substance is already asked through their discrepancy or adjustment question.
COVERED_FLAGS = frozenset({"material_discrepancy", "adjustment_inconsistent", "related_party"})

_ASKS: dict[str, str] = {
    "owner_compensation": "Please give the owner's current total compensation, the role they "
    "perform, and the cost of hiring a replacement at market rates, with the benchmark used.",
    "related_party": "Please provide the agreement, the amount paid in the period, and an "
    "independent estimate of the market rate, and confirm whether the terms will change at "
    "completion.",
    "legal_litigation": "Please describe the matter, its current status and any settlement, and "
    "confirm whether further costs are expected; provide the invoices behind the amount.",
    "restructuring": "Please break the amount down by nature (redundancy, relocation, other), "
    "provide supporting invoices or payroll records, and list similar costs in prior years.",
    "non_recurring": "Please provide the invoices and the engagement scope, and explain why "
    "the cost will not recur after completion.",
    "transaction_costs": "Please confirm these costs relate only to the sale process and provide "
    "the invoices.",
    "pro_forma": "Please provide the calculation, the signed contracts or completed actions it "
    "relies on, and when the effect is expected to show in reported results.",
    "synergies": "Please provide the calculation and the actions taken so far, and explain why "
    "the savings are available to any buyer rather than this one.",
    "accounting": "Please explain the accounting treatment being adjusted, and give the policy "
    "applied in the audited accounts.",
    "other": "Please explain what the adjustment represents and provide the supporting "
    "calculation and documents.",
}
_FLAG_TOPICS = {
    "earnings_quality": "earnings",
    "financial_performance": "earnings",
    "cash": "cash",
    "leverage": "debt",
    "customers": "customers",
    "data_integrity": "data",
    "reconciliation": "revenue",
}
_FLAG_ASKS: dict[str, str] = {
    "adjustments_share": "Please walk us through each adjustment and the evidence available "
    "for it.",
    "forward_looking_adjustments": "Please provide signed contracts or evidence of completed "
    "actions for each forward-looking adjustment.",
    "bridge_does_not_foot": "Please provide a corrected bridge that adds up, and confirm which "
    "adjustments it includes.",
    "recurring_one_off": "Please explain why this cost is treated as non-recurring when it "
    "appears in more than one year.",
    "revenue_decline": "Please explain the decline and how much of it is expected to persist.",
    "margin_decline": "Please explain the drivers of the margin change (price, mix, input "
    "costs) and the outlook.",
    "cash_conversion": "Please provide a bridge from EBITDA to operating cash flow, with the "
    "working capital movements explained.",
    "capex_below_depreciation": "Please provide the capital expenditure plan and any deferred "
    "maintenance, and the expected level of maintenance capex.",
    "leverage": "Please provide the debt schedule, covenants and headroom.",
    "projection_step_up": "Please set out the assumptions behind the projected growth, with "
    "the contracts or pipeline that support it.",
    "customer_concentration": "Please provide revenue by customer for the last three years, "
    "contract terms and renewal dates for the largest customers.",
    "missing_periods": "Please provide figures for the missing periods.",
    "spreadsheet_totals": "Please provide a recalculated version of the workbook and confirm "
    "which figures are final.",
    "hidden_content": "Please explain the hidden rows, columns or sheets, and whether their "
    "contents affect the reported figures.",
    "audit_opinion": "Please provide the full auditor's report and management's response to "
    "the matters raised.",
    "unreviewed_low_confidence": "",
}


@dataclass(slots=True)
class Candidate:
    signature: str
    source_kind: str
    source_ref: dict[str, Any]
    topic: str
    priority: str
    text: str
    evidence: list[dict[str, Any]]


def _signature(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:64]


def _topic(metric: str) -> str:
    if metric in ("revenue",):
        return "revenue"
    if metric in ("operating_cash_flow", "capital_expenditure", "cash"):
        return "cash"
    if metric in ("total_debt", "long_term_debt", "interest_expense"):
        return "debt"
    if metric == "adjusted_ebitda":
        return "adjustments"
    return "earnings"


def _locator_text(locator: dict[str, Any]) -> str:
    kind = locator.get("kind")
    if kind == "pdf_page":
        return f"p.{locator.get('page')}"
    if kind == "sheet_range":
        return f"{locator.get('sheet')}!{locator.get('range')}"
    if kind == "slide":
        return f"slide {locator.get('slide')}"
    if kind == "image_region":
        return f"frame {locator.get('frame')}"
    return ""


def _cite(name: str, locator: dict[str, Any]) -> str:
    where = _locator_text(locator)
    return f"{name}, {where}" if where else name


def _discrepancy_candidates(context: DealContext) -> list[Candidate]:
    views = {view.fact.id: view for view in context.views}
    found: list[Candidate] = []
    for record in context.visible_discrepancies():
        if record.status != "open":
            continue
        a, b = views.get(record.fact_a_id), views.get(record.fact_b_id)
        if a is None or b is None:
            continue
        currency = a.fact.currency or b.fact.currency
        name_a, name_b = display_name(a.document.file_name), display_name(b.document.file_name)
        pct = abs(record.pct_difference) if record.pct_difference is not None else None
        # Both amounts in the coarser of the two documents' scales ($181m, not $181,000k).
        scale = max(
            (a.fact.scale, b.fact.scale), key=lambda s: SCALE_FACTOR.get(s or "ones", 1.0)
        )
        metric = label_for(record.metric)
        text = (
            f"{metric} for {record.period_label} is "
            f"{money(record.value_a, scale, currency)} in {_cite(name_a, a.fact.locator)} "
            f"but {money(record.value_b, scale, currency)} "
            f"in {_cite(name_b, b.fact.locator)}"
            + (f", a difference of {percent(pct)}" if pct is not None else "")
            + ". Please reconcile the two figures and explain what accounts for the difference "
            "(definitions, adjustments, timing or restatement), and confirm which is final."
        )
        found.append(
            Candidate(
                signature=_signature("discrepancy", record.signature),
                source_kind="discrepancy",
                source_ref={
                    "discrepancy_id": record.id,
                    "metric": record.metric,
                    "period": record.period_label,
                },
                topic=_topic(record.metric),
                priority="high" if pct is not None and pct >= 0.05 else "medium",
                text=text,
                evidence=[_fact_evidence(a), _fact_evidence(b)],
            )
        )
    return found


def _fact_evidence(view: Any) -> dict[str, Any]:
    return {
        "document_id": view.document.id,
        "document_name": display_name(view.document.file_name),
        "locator": view.fact.locator,
        "excerpt": f"{view.fact.raw_label} {view.fact.period_label}: {view.fact.raw_text}",
    }


def _adjustment_candidates(periods: list[PeriodBridge], currency: str | None) -> list[Candidate]:
    found: list[Candidate] = []
    for period in periods:
        for item in period.items:
            if item.origin != "management" or item.state == "rejected" or not item.sources:
                continue
            found.append(_adjustment_question(period, item, currency))
    return found


def _adjustment_question(period: PeriodBridge, item: BridgeItem, currency: str | None) -> Candidate:
    lead = item.sources[0]
    amount = (
        money(item.management_amount, period.scale, currency)
        if item.management_amount is not None
        else lead.raw_text
    )
    text = (
        f"The {period.period_label} EBITDA bridge in "
        f"{_cite(lead.document_name, lead.locator)} adds "
        f"back {amount} for “{item.label}”. {_ASKS.get(item.category, _ASKS['other'])}"
    )
    if not item.consistent:
        amounts = ", ".join(
            f"{money(s.value, s.scale, currency)} in {s.document_name}" for s in item.sources
        )
        text += (
            f" The amount differs between documents ({amounts}); please confirm the correct one."
        )
    if item.missing_from:
        text += (
            f" It is not included in {', '.join(item.missing_from)}; please explain why it was "
            "added."
        )
    priority = (
        "high"
        if item.scrutiny == "high" or not item.consistent or item.missing_from
        else "medium"
        if item.scrutiny == "medium"
        else "low"
    )
    evidence = [
        {
            "document_id": s.document_id,
            "document_name": s.document_name,
            "locator": s.locator,
            "excerpt": f"{s.label}: {s.raw_text}",
        }
        for s in item.sources
    ] + [
        {
            "document_id": m.document_id,
            "document_name": m.document_name,
            "locator": m.locator,
            "excerpt": m.excerpt,
        }
        for m in item.mentions[:2]
    ]
    return Candidate(
        signature=_signature("adjustment", period.period_label, item.key),
        source_kind="adjustment",
        source_ref={"period": period.period_label, "item_key": item.key},
        topic="adjustments",
        priority=priority,
        text=text,
        evidence=evidence,
    )


def _flag_candidates(flags: list[RedFlag]) -> list[Candidate]:
    found: list[Candidate] = []
    for flag in flags:
        ask = _FLAG_ASKS.get(flag.code, "")
        if flag.status == "dismissed" or flag.code in COVERED_FLAGS or not ask:
            continue
        found.append(
            Candidate(
                signature=_signature("red_flag", flag.signature),
                source_kind="red_flag",
                source_ref={"signature": flag.signature, "code": flag.code},
                topic=_FLAG_TOPICS.get(flag.category, "other"),
                priority=flag.severity,
                text=f"{flag.title}. {flag.detail} {ask}",
                evidence=[e.model_dump() for e in flag.evidence],
            )
        )
    return found


def candidates(context: DealContext, flags: list[RedFlag] | None = None) -> list[Candidate]:
    flags = evaluate(context) if flags is None else flags
    currency = next((v.fact.currency for v in context.views if v.fact.currency), None)
    return [
        *_discrepancy_candidates(context),
        *_adjustment_candidates(context.bridge.periods, currency),
        *_flag_candidates(flags),
    ]


def questions_for(session: Session, deal_room_id: str) -> list[ManagementQuestionModel]:
    order = {p: i for i, p in enumerate(PRIORITIES)}
    statuses = {s: i for i, s in enumerate(QUESTION_STATUSES)}
    found = session.execute(
        select(ManagementQuestionModel).where(ManagementQuestionModel.deal_room_id == deal_room_id)
    ).scalars()
    return sorted(
        found,
        key=lambda q: (
            q.status in ("closed", "dismissed"),
            order.get(q.priority, 3),
            q.topic,
            statuses.get(q.status, 9),
            q.created_at,
        ),
    )


def generate(context: DealContext) -> tuple[int, set[str]]:
    """Add questions for evidence that has none yet. Returns (created, live signatures): the
    signatures of every question the current evidence would produce, so callers can mark the
    rest stale."""

    session = context.session
    existing = {
        q.signature
        for q in session.execute(
            select(ManagementQuestionModel).where(
                ManagementQuestionModel.deal_room_id == context.deal.id
            )
        ).scalars()
        if q.signature
    }
    found = candidates(context)
    created = 0
    for candidate in found:
        if candidate.signature in existing:
            continue
        existing.add(candidate.signature)
        session.add(
            ManagementQuestionModel(
                organization_id=context.deal.organization_id,
                deal_room_id=context.deal.id,
                signature=candidate.signature,
                source_kind=candidate.source_kind,
                source_ref=candidate.source_ref,
                topic=candidate.topic,
                priority=candidate.priority,
                text=candidate.text,
                generated_text=candidate.text,
                evidence=candidate.evidence,
                status="draft",
                created_by=None,
            )
        )
        created += 1
    session.flush()
    if created:
        ActivityRepository(session).record(
            context.user,
            "questions.generated",
            "deal_room",
            context.deal.id,
            deal_room_id=context.deal.id,
            details={"created": created},
        )
    return created, {c.signature for c in found}


class QuestionError(ValueError):
    pass


def create_manual(
    session: Session,
    context: DealContext,
    *,
    text: str,
    topic: str,
    priority: str,
) -> ManagementQuestionModel:
    text = text.strip()
    if not text:
        raise QuestionError("Write the question.")
    _check(topic=topic, priority=priority)
    question = ManagementQuestionModel(
        organization_id=context.deal.organization_id,
        deal_room_id=context.deal.id,
        signature=None,
        source_kind="manual",
        source_ref={},
        topic=topic,
        priority=priority,
        text=text,
        evidence=[],
        status="draft",
        created_by=context.user.id,
        updated_by=context.user.id,
    )
    session.add(question)
    session.flush()
    ActivityRepository(session).record(
        context.user,
        "question.created",
        "question",
        question.id,
        deal_room_id=context.deal.id,
        details={"topic": topic},
    )
    return question


def _check(**values: str | None) -> None:
    allowed = {"topic": TOPICS, "priority": PRIORITIES, "status": QUESTION_STATUSES}
    for name, value in values.items():
        if value is not None and value not in allowed[name]:
            raise QuestionError(f"{name.capitalize()} must be one of: {', '.join(allowed[name])}.")


def update(
    session: Session,
    question: ManagementQuestionModel,
    user: UserPublic,
    *,
    text: str | None = None,
    topic: str | None = None,
    priority: str | None = None,
    status: str | None = None,
    answer: str | None = None,
) -> ManagementQuestionModel:
    _check(topic=topic, priority=priority, status=status)
    changes: dict[str, Any] = {}
    if text is not None:
        if not text.strip():
            raise QuestionError("A question cannot be empty.")
        question.text = text.strip()
        changes["text"] = True
    if topic is not None:
        question.topic = topic
        changes["topic"] = topic
    if priority is not None:
        question.priority = priority
        changes["priority"] = priority
    if answer is not None:
        question.answer = answer.strip() or None
        question.answered_at = datetime.now(UTC) if question.answer else None
        changes["answer"] = bool(question.answer)
        if question.answer and status is None and question.status in ("draft", "ready", "sent"):
            status = "answered"
    if status is not None:
        if status == "answered" and not question.answer:
            raise QuestionError("Record the answer before marking the question answered.")
        question.status = status
        changes["status"] = status
    question.updated_by = user.id
    question.updated_at = datetime.now(UTC)
    session.flush()
    ActivityRepository(session).record(
        user,
        "question.updated",
        "question",
        question.id,
        deal_room_id=question.deal_room_id,
        details=changes,
    )
    return question


__all__ = [
    "PRIORITIES",
    "QUESTION_STATUSES",
    "TOPICS",
    "QuestionError",
    "candidates",
    "create_manual",
    "generate",
    "questions_for",
    "update",
]
