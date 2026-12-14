"""One-call summaries for the dashboard: a deal's diligence status (the deal workspace's
Summary tab) and the overview across every deal the user can open.

Only counts and figures already computed elsewhere (facts, discrepancies, the bridge, flags,
questions); nothing new is derived here except progress, which is the share of each review
step the team has completed.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings
from pe_analyst.db.models import (
    ActivityEventModel,
    DealRoomModel,
    ManagementQuestionModel,
    UserModel,
)
from pe_analyst.deal_rooms.repository import DealRoomRepository
from pe_analyst.document_intelligence.repository import DocumentRepository
from pe_analyst.document_intelligence.schemas import display_name
from pe_analyst.evidence.metrics import label_for

from .context import DealContext, load_context
from .exports import currency_of, display_scale, key_figures
from .flags import RedFlag, evaluate
from .questions import questions_for

OPEN_QUESTION_STATUSES = frozenset({"draft", "ready", "sent"})


class ProgressStep(BaseModel):
    key: str
    label: str
    done: int
    total: int
    tab: str


class FigureCell(BaseModel):
    value: float | None
    basis: str | None
    status: str
    document_name: str
    locator: dict[str, Any]


class FigureRow(BaseModel):
    metric: str
    label: str
    values: dict[str, FigureCell]


class BridgeHeadline(BaseModel):
    period_label: str
    base: float | None
    management_adjusted: float | None
    diligence_adjusted: float | None
    management_adjustments_total: float | None
    pending_count: int
    pending_total: float
    decided_count: int
    items: int
    adjustments_pct_of_base: float | None
    base_margin: float | None
    diligence_margin: float | None


class DealSummary(BaseModel):
    deal_id: str
    name: str
    company_name: str | None
    sector: str | None
    status: str
    currency: str | None
    scale: str
    documents: dict[str, Any]
    facts: dict[str, int]
    discrepancies: dict[str, int]
    flags: dict[str, int]
    top_flags: list[RedFlag]
    bridge: BridgeHeadline | None
    questions: dict[str, int]
    periods: list[str]
    key_figures: list[FigureRow]
    progress: list[ProgressStep]
    progress_ratio: float | None
    last_activity: datetime | None


def deal_summary(
    context: DealContext,
    flags: list[RedFlag] | None = None,
    questions: list[ManagementQuestionModel] | None = None,
) -> DealSummary:
    session = context.session
    deal = context.deal
    flags = evaluate(context) if flags is None else flags
    questions = questions_for(session, deal.id) if questions is None else questions
    all_documents = DocumentRepository(session).visible(
        context.user, deal_room_id=deal.id, latest_only=True
    )
    doc_status = Counter(d.status for d in all_documents)
    fact_status = Counter(v.status for v in context.views)
    disc_status = Counter(d.status for d in context.visible_discrepancies())
    live = [f for f in flags if f.status != "dismissed"]
    flag_status = Counter(f.status for f in flags)
    q_status = Counter(q.status for q in questions)
    q_live = [q for q in questions if q.status in OPEN_QUESTION_STATUSES]

    periods = context.bridge.periods
    headline = None
    if periods:
        latest = max(periods, key=lambda p: (len(p.period_label), p.period_label))
        headline = BridgeHeadline(
            period_label=latest.period_label,
            base=latest.base.value if latest.base else None,
            management_adjusted=latest.management_adjusted,
            diligence_adjusted=latest.diligence_adjusted,
            management_adjustments_total=latest.management_adjustments_total,
            pending_count=latest.pending_count,
            pending_total=latest.pending_total,
            decided_count=latest.decided_count,
            items=len(latest.items),
            adjustments_pct_of_base=latest.adjustments_pct_of_base,
            base_margin=latest.base_margin,
            diligence_margin=latest.diligence_margin,
        )

    fy_periods, table = key_figures(context)
    rows = [
        FigureRow(
            metric=metric,
            label=label_for(metric),
            values={
                period: FigureCell(
                    value=view.current_value,
                    basis=view.fact.basis,
                    status=view.status,
                    document_name=display_name(view.document.file_name),
                    locator=view.fact.locator,
                )
                for period, view in by_period.items()
            },
        )
        for metric, by_period in table.items()
    ]

    items = [i for p in periods for i in p.items]
    steps = [
        ProgressStep(
            key="documents",
            label="Documents read",
            tab="documents",
            done=doc_status["processed"],
            total=len(all_documents),
        ),
        ProgressStep(
            key="figures",
            label="Figures reviewed",
            tab="figures",
            done=len(context.views) - fact_status["pending"],
            total=len(context.views),
        ),
        ProgressStep(
            key="discrepancies",
            label="Discrepancies resolved",
            tab="figures",
            done=disc_status["resolved"],
            total=disc_status["open"] + disc_status["resolved"],
        ),
        ProgressStep(
            key="adjustments",
            label="Adjustments decided",
            tab="bridge",
            done=sum(i.state != "pending" for i in items),
            total=len(items),
        ),
        ProgressStep(
            key="flags",
            label="Red flags reviewed",
            tab="flags",
            done=flag_status["confirmed"] + flag_status["dismissed"],
            total=len(flags),
        ),
        ProgressStep(
            key="questions",
            label="Questions answered",
            tab="questions",
            done=q_status["answered"] + q_status["closed"],
            total=len(questions) - q_status["dismissed"],
        ),
    ]
    done = sum(s.done for s in steps if s.total)
    total = sum(s.total for s in steps if s.total)

    last = session.execute(
        select(ActivityEventModel.created_at)
        .where(ActivityEventModel.deal_room_id == deal.id)
        .order_by(ActivityEventModel.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    return DealSummary(
        deal_id=deal.id,
        name=deal.name,
        company_name=deal.company_name,
        sector=deal.sector,
        status=deal.status,
        currency=currency_of(context),
        scale=display_scale(context),
        documents={
            "total": len(all_documents),
            "processed": doc_status["processed"],
            "in_progress": doc_status["queued"] + doc_status["processing"],
            "failed": doc_status["failed"],
            "by_type": dict(
                Counter(
                    d.document_type or "unclassified"
                    for d in all_documents
                    if d.status == "processed"
                )
            ),
        },
        facts={
            "total": len(context.views),
            **{k: fact_status[k] for k in ("pending", "accepted", "corrected", "rejected")},
        },
        discrepancies={"open": disc_status["open"], "resolved": disc_status["resolved"]},
        flags={
            "high": sum(f.severity == "high" for f in live),
            "medium": sum(f.severity == "medium" for f in live),
            "low": sum(f.severity == "low" for f in live),
            "open": flag_status["open"],
            "confirmed": flag_status["confirmed"],
            "dismissed": flag_status["dismissed"],
        },
        top_flags=live[:5],
        bridge=headline,
        questions={
            "total": len(questions),
            "open": len(q_live),
            "open_high": sum(q.priority == "high" for q in q_live),
            "draft": q_status["draft"],
            "sent": q_status["sent"],
            "answered": q_status["answered"] + q_status["closed"],
        },
        periods=fy_periods,
        key_figures=rows,
        progress=steps,
        progress_ratio=round(done / total, 4) if total else None,
        last_activity=last,
    )


# ---------------------------------------------------------------------------
# Overview across deals
# ---------------------------------------------------------------------------


class DealRow(BaseModel):
    deal_id: str
    name: str
    company_name: str | None
    status: str
    documents: int
    facts_pending: int
    open_discrepancies: int
    high_flags: int
    open_flags: int
    pending_adjustments: int
    open_questions: int
    period_label: str | None
    management_adjusted: float | None
    diligence_adjusted: float | None
    currency: str | None
    progress_ratio: float | None
    last_activity: datetime | None


class AttentionItem(BaseModel):
    deal_id: str
    deal_name: str
    severity: str
    title: str
    detail: str
    code: str


class OverviewActivity(BaseModel):
    id: int
    deal_id: str | None
    deal_name: str | None
    actor_email: str | None
    verb: str
    details: dict[str, Any] | None
    created_at: datetime


class Overview(BaseModel):
    totals: dict[str, int]
    by_stage: dict[str, int]
    deals: list[DealRow]
    attention: list[AttentionItem]
    activity: list[OverviewActivity]


def overview(session: Session, settings: Settings, user: UserPublic) -> Overview:
    deals: list[DealRoomModel] = DealRoomRepository(session).list_for(user)
    rows: list[DealRow] = []
    attention: list[AttentionItem] = []
    for deal in deals:
        context = load_context(session, settings, deal, user)
        flags = evaluate(context)
        summary = deal_summary(context, flags)
        rows.append(
            DealRow(
                deal_id=deal.id,
                name=deal.name,
                company_name=deal.company_name,
                status=deal.status,
                documents=summary.documents["total"],
                facts_pending=summary.facts["pending"],
                open_discrepancies=summary.discrepancies["open"],
                high_flags=summary.flags["high"],
                open_flags=summary.flags["open"],
                pending_adjustments=summary.bridge.pending_count if summary.bridge else 0,
                open_questions=summary.questions["open"],
                period_label=summary.bridge.period_label if summary.bridge else None,
                management_adjusted=summary.bridge.management_adjusted if summary.bridge else None,
                diligence_adjusted=summary.bridge.diligence_adjusted if summary.bridge else None,
                currency=summary.currency,
                progress_ratio=summary.progress_ratio,
                last_activity=summary.last_activity,
            )
        )
        for flag in flags:
            if flag.severity == "high" and flag.status != "dismissed":
                attention.append(
                    AttentionItem(
                        deal_id=deal.id,
                        deal_name=deal.name,
                        severity=flag.severity,
                        title=flag.title,
                        detail=flag.detail,
                        code=flag.code,
                    )
                )
    names = {deal.id: deal.name for deal in deals}
    events = (
        list(
            session.execute(
                select(ActivityEventModel)
                .where(ActivityEventModel.deal_room_id.in_(list(names)))
                .order_by(ActivityEventModel.id.desc())
                .limit(15)
            ).scalars()
        )
        if names
        else []
    )
    emails = (
        {
            u.id: u.email
            for u in session.execute(
                select(UserModel).where(
                    UserModel.id.in_({e.actor_id for e in events if e.actor_id})
                )
            ).scalars()
        }
        if events
        else {}
    )
    rows.sort(
        key=lambda r: (
            r.last_activity is None,
            -(r.last_activity.timestamp()) if r.last_activity else 0,
        )
    )
    return Overview(
        totals={
            "deals": len(deals),
            "documents": sum(r.documents for r in rows),
            "facts_pending": sum(r.facts_pending for r in rows),
            "open_discrepancies": sum(r.open_discrepancies for r in rows),
            "high_flags": sum(r.high_flags for r in rows),
            "pending_adjustments": sum(r.pending_adjustments for r in rows),
            "open_questions": sum(r.open_questions for r in rows),
        },
        by_stage=dict(Counter(deal.status for deal in deals)),
        deals=rows,
        attention=attention[:12],
        activity=[
            OverviewActivity(
                id=e.id,
                deal_id=e.deal_room_id,
                deal_name=names.get(e.deal_room_id or ""),
                actor_email=emails.get(e.actor_id) if e.actor_id else None,
                verb=e.verb,
                details=e.details,
                created_at=e.created_at,
            )
            for e in events
        ],
    )


__all__ = ["DealSummary", "Overview", "deal_summary", "overview"]
