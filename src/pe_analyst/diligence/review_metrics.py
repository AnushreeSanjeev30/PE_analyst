"""How well the system did on a deal, measured from what the deal team did with its output
(Phase 10: real-document evaluation and pilots).

On real documents there is no answer key, so the analysts' own reviews are the measurement:

* **Extraction**: of the facts analysts reviewed, how many they accepted as read, corrected
  or rejected. Corrections and rejections are extraction errors the team caught.
* **Reconciliation**: discrepancies found, and how they were resolved.
* **Bridge**: adjustments found, how the team decided them, and the gap between
  management's and the diligence EBITDA.
* **Flags**: how many the team confirmed and how many it dismissed (a dismissal is the
  closest measure of a false positive).
* **Questions**: generated, edited before use (wording the team changed), added by hand,
  sent and answered.
* **Time**: from the first upload to the first draft of questions and to the latest review,
  from the activity log.

Nothing here is estimated: each number is a count of recorded actions.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from pe_analyst.db.models import ActivityEventModel, ManagementQuestionModel

from .context import DealContext
from .flags import RedFlag


class ReviewMetrics(BaseModel):
    documents: dict[str, Any]
    facts: dict[str, Any]
    discrepancies: dict[str, Any]
    bridge: dict[str, Any]
    flags: dict[str, Any]
    questions: dict[str, Any]
    timeline: dict[str, Any]


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _hours(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() / 3600, 2)


def compute(
    context: DealContext, flags: list[RedFlag], questions: list[ManagementQuestionModel]
) -> ReviewMetrics:
    views = context.views
    status = Counter(v.status for v in views)
    reviewed = status["accepted"] + status["corrected"] + status["rejected"]
    methods = Counter(v.fact.method for v in views)
    by_method: dict[str, dict[str, Any]] = {}
    for method in methods:
        group = [v for v in views if v.fact.method == method]
        done = [v for v in group if v.status != "pending"]
        errors = sum(v.status in ("corrected", "rejected") for v in done)
        by_method[method] = {
            "facts": len(group),
            "reviewed": len(done),
            "error_rate": _rate(errors, len(done)),
        }

    disc = [d for d in context.visible_discrepancies()]
    disc_status = Counter(d.status for d in disc)
    resolutions = Counter(d.resolution for d in disc if d.status == "resolved")

    items = [i for p in context.bridge.periods for i in p.items]
    states = Counter(i.state for i in items)
    gaps = [
        {
            "period": p.period_label,
            "management_adjusted": p.management_adjusted,
            "diligence_adjusted": p.diligence_adjusted,
            "difference": (
                p.diligence_adjusted - p.management_adjusted
                if p.diligence_adjusted is not None and p.management_adjusted is not None
                else None
            ),
            "pending": p.pending_count,
        }
        for p in context.bridge.periods
    ]

    flag_status = Counter(f.status for f in flags)
    decided_flags = flag_status["confirmed"] + flag_status["dismissed"]

    generated = [q for q in questions if q.source_kind != "manual"]
    edited = sum(1 for q in generated if q.generated_text and q.text != q.generated_text)
    q_status = Counter(q.status for q in questions)

    events = list(
        context.session.execute(
            select(ActivityEventModel)
            .where(ActivityEventModel.deal_room_id == context.deal.id)
            .order_by(ActivityEventModel.id)
        ).scalars()
    )
    first_upload = next((e.created_at for e in events if e.verb == "document.uploaded"), None)
    first_questions = next((e.created_at for e in events if e.verb == "questions.generated"), None)
    review_verbs = ("fact.", "adjustment.", "red_flag.", "discrepancy.resolved", "question.")
    last_review = next(
        (e.created_at for e in reversed(events) if e.verb.startswith(review_verbs)), None
    )

    return ReviewMetrics(
        documents={
            "processed": len(context.documents),
            "by_type": dict(Counter(d.document_type or "unclassified" for d in context.documents)),
            "by_format": dict(Counter(d.processor or "unknown" for d in context.documents)),
        },
        facts={
            "total": len(views),
            "by_status": dict(status),
            "reviewed": reviewed,
            "review_coverage": _rate(reviewed, len(views)),
            # Of the reviewed facts, the share the team had to correct or reject.
            "error_rate": _rate(status["corrected"] + status["rejected"], reviewed),
            "correction_rate": _rate(status["corrected"], reviewed),
            "rejection_rate": _rate(status["rejected"], reviewed),
            "by_method": by_method,
            "mean_confidence": (
                round(sum(v.fact.confidence for v in views) / len(views), 4) if views else None
            ),
        },
        discrepancies={
            "total": len(disc),
            "by_status": dict(disc_status),
            "resolutions": {str(k): v for k, v in resolutions.items()},
        },
        bridge={
            "periods": len(context.bridge.periods),
            "items": len(items),
            "by_state": dict(states),
            "analyst_added": sum(i.origin == "analyst" for i in items),
            "decided_rate": _rate(len(items) - states["pending"], len(items)),
            "ebitda": gaps,
        },
        flags={
            "total": len(flags),
            "by_severity": dict(Counter(f.severity for f in flags)),
            "by_status": dict(flag_status),
            "by_code": dict(Counter(f.code for f in flags)),
            # Of the flags the team decided, the share it dismissed.
            "dismissal_rate": _rate(flag_status["dismissed"], decided_flags),
        },
        questions={
            "total": len(questions),
            "generated": len(generated),
            "manual": len(questions) - len(generated),
            "edited_before_use": edited,
            "edit_rate": _rate(edited, len(generated)),
            "by_status": dict(q_status),
            "answered": q_status["answered"] + q_status["closed"],
        },
        timeline={
            "first_upload": first_upload,
            "first_questions": first_questions,
            "last_review": last_review,
            "hours_to_first_questions": _hours(first_upload, first_questions),
            "hours_to_last_review": _hours(first_upload, last_review),
        },
    )


__all__ = ["ReviewMetrics", "compute"]
