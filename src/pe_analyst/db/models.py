"""ORM models: users, organizations, audit and activity logs, deal rooms, documents, deal
analyses, RAG vector chunks.

Every row of tenant data carries ``organization_id``. The organization is the hard isolation
boundary: no query may return rows from an organization the caller does not belong to.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, BigInteger, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from pe_analyst.core.config import get_settings

from .base import Base

# Fixed at the schema/migration level -- must match the configured embedding provider's output
# size (``Settings.embedding_dimension``). Changing it requires a new Alembic migration, not a
# runtime setting flip.
EMBEDDING_DIMENSION = get_settings().embedding_dimension


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    # Platform-level role ("analyst" or "admin"). It does not grant access to any
    # organization's data; that comes only from ``organization_members``.
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="analyst")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OrganizationModel(Base):
    """A tenant: a firm or team. All deals, documents and analyses belong to exactly one."""

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OrganizationMemberModel(Base):
    """Membership of a user in an organization, with the user's role there:
    ``owner`` | ``admin`` | ``member``. Owners and admins see everything in the organization
    and manage its members."""

    __tablename__ = "organization_members"

    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ActivityEventModel(Base):
    """A business event ("added a member", "archived the deal"), as opposed to the raw HTTP
    request trail in ``audit_log``. Kept when the deal or user it mentions is deleted, so the
    ids are plain columns, not foreign keys."""

    __tablename__ = "activity_events"
    __table_args__ = (Index("ix_activity_events_org_deal", "organization_id", "deal_room_id"),)

    # Sequential, so events written within the same clock tick still have a defined order.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    deal_room_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    verb: Mapped[str] = mapped_column(String(64), nullable=False)
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditLogModel(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(String(2048), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DealRoomModel(Base):
    """A deal and the team working on it. Documents and analyses filed in a room are visible
    to its owner and every member."""

    __tablename__ = "deal_rooms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # One of ``DEAL_STATUSES`` (deal_rooms.repository). Archiving is separate from status so a
    # deal keeps its stage when it is archived and reopened.
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="screening")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=_now
    )


class DealRoomMemberModel(Base):
    __tablename__ = "deal_room_members"

    deal_room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DocumentModel(Base):
    """One version of an uploaded document: who uploaded it, where it is filed, where the
    original is stored, and how far processing has got. The extracted report itself is stored
    as JSON on disk (until the evidence layer replaces it).

    Versions of the same document share ``family_id``; the first version's id is the family id.
    """

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_org_sha256", "organization_id", "sha256"),
        Index("uq_documents_family_version", "family_id", "version", unique=True),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family_id: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Content hash of the original, for duplicate detection. NULL for documents uploaded
    # before hashing existed.
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    # queued | processing | processed | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # One of ``DOCUMENT_TYPES`` (documents.classification); NULL until classified.
    document_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # "rules" | "llm" | "analyst": what decided ``document_type``.
    classification_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # {"confidence": float, "signals": [...], "suggested": {...}} -- why the type was chosen.
    classification: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deal_room_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DealAnalysisModel(Base):
    """One underwriting run: its inputs, its status, and the full report once finished."""

    __tablename__ = "deal_analyses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # The analysis keeps its full request, so it outlives a deleted source document.
    document_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    deal_room_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    recommendation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobModel(Base):
    """A unit of background work. Workers claim jobs with ``SELECT ... FOR UPDATE SKIP
    LOCKED``, so several workers never run the same job. See ``pe_analyst.jobs``."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_run_after", "status", "run_after"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    # queued | running | succeeded | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FinancialFactModel(Base):
    """One financial figure as extracted from one document: the canonical fact every module
    reads. Facts are never modified after they are written. Analyst decisions are separate
    ``fact_reviews`` rows, and the fact's current value is derived from the latest review.
    """

    __tablename__ = "financial_facts"
    __table_args__ = (
        Index("ix_financial_facts_org_metric_period", "organization_id", "metric", "period_label"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # One of ``METRICS`` (evidence.metrics).
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_label: Mapped[str] = mapped_column(String(512), nullable=False)
    # As written, in the document's own scale and sign: "(13,500)" -> -13500.
    reported_value: Mapped[float] = mapped_column(Float, nullable=False)
    raw_text: Mapped[str] = mapped_column(String(128), nullable=False)
    # ones | thousands | millions | billions; NULL when the document states no unit.
    scale: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # In single currency units, sign-normalized (costs positive). NULL when ``scale`` is NULL:
    # a figure whose unit is unknown is never given one.
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    period_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    period_type: Mapped[str | None] = mapped_column(String(8), nullable=True)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # actual | projected | budget | ltm; NULL when nothing says which.
    basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Where ``basis`` came from: "header" (the column says so) or "document_type" (audited
    # accounts report actuals). NULL with basis NULL.
    basis_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="consolidated")
    # SourceLocator JSON (document_intelligence.extraction).
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    table_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    processor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # reported | calculated  (analyst_confirmed is a review state, see fact_reviews)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    # Ids of the facts a calculated fact was computed from, and how.
    derived_from: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    formula: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class FactReviewModel(Base):
    """An analyst decision on a fact. Append-only: a later review supersedes an earlier one,
    and both stay, so the original extraction and every change are always visible."""

    __tablename__ = "fact_reviews"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    fact_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False,
        index=True,
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    # accept | correct | reject
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # For "correct": the value as the document should be read, in the fact's own scale.
    corrected_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DiscrepancyModel(Base):
    """Two documents disagree about the same metric for the same period. Never resolved
    automatically: the analyst records which figure stands, or why both do."""

    __tablename__ = "discrepancies"
    __table_args__ = (
        Index("uq_discrepancies_deal_signature", "deal_room_id", "signature", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    deal_room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The facts compared, sorted, as one key, so recomputing finds the same record again.
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    period_label: Mapped[str] = mapped_column(String(32), nullable=False)
    fact_a_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False
    )
    fact_b_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False
    )
    value_a: Mapped[float] = mapped_column(Float, nullable=False)
    value_b: Mapped[float] = mapped_column(Float, nullable=False)
    difference: Mapped[float] = mapped_column(Float, nullable=False)
    pct_difference: Mapped[float | None] = mapped_column(Float, nullable=True)
    # [{"code": ..., "text": ...}] -- possible explanations the data supports; not conclusions.
    reasons: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False)
    # open | resolved
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    # a_correct | b_correct | both_valid | neither
    resolution: Mapped[str | None] = mapped_column(String(16), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EbitdaBridgeModel(Base):
    """A management bridge from reported to adjusted EBITDA, as one document states it for one
    period: its first line (reported EBITDA) and last line (adjusted EBITDA), as written.
    Never modified; the adjustments between them are ``ebitda_adjustments``."""

    __tablename__ = "ebitda_bridges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period_label: Mapped[str] = mapped_column(String(32), nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_label: Mapped[str] = mapped_column(String(512), nullable=False)
    start_value: Mapped[float] = mapped_column(Float, nullable=False)
    end_label: Mapped[str] = mapped_column(String(512), nullable=False)
    end_value: Mapped[float] = mapped_column(Float, nullable=False)
    scale: Mapped[str | None] = mapped_column(String(16), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    table_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EbitdaAdjustmentModel(Base):
    """One management adjustment (add-back or deduction) in a bridge, as written. Never
    modified: the analyst's view is ``adjustment_decisions``."""

    __tablename__ = "ebitda_adjustments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    bridge_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ebitda_bridges.id", ondelete="CASCADE"), nullable=False,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String(512), nullable=False)
    # The label normalized: how the same adjustment is matched across documents.
    item_key: Mapped[str] = mapped_column(String(255), nullable=False)
    # As written, in the document's own scale and sign (add-backs positive).
    reported_amount: Mapped[float] = mapped_column(Float, nullable=False)
    raw_text: Mapped[str] = mapped_column(String(128), nullable=False)
    scale: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # In single currency units; NULL when the document states no unit.
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    period_label: Mapped[str] = mapped_column(String(32), nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # From the label, by rule (evidence.adjustments); the analyst may recategorize.
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AdjustmentDecisionModel(Base):
    """The analyst's view of one adjustment item in a deal's bridge for one period.
    Append-only: the latest decision for (deal, period, item) is current; earlier ones stay as
    the record. ``add`` creates an analyst adjustment management did not make."""

    __tablename__ = "adjustment_decisions"
    __table_args__ = (
        Index("ix_adjustment_decisions_deal_period", "deal_room_id", "period_label"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    deal_room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False
    )
    period_label: Mapped[str] = mapped_column(String(32), nullable=False)
    item_key: Mapped[str] = mapped_column(String(255), nullable=False)
    # accept | adjust | reject | add | recategorize
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # For adjust and add: the amount the analyst accepts, in single currency units.
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    label: Mapped[str | None] = mapped_column(String(512), nullable=True)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RedFlagReviewModel(Base):
    """An analyst's disposition of a red flag (flags themselves are recomputed from the data
    on every read). Append-only; the latest review for a flag's signature is current."""

    __tablename__ = "red_flag_reviews"
    __table_args__ = (Index("ix_red_flag_reviews_deal_signature", "deal_room_id", "signature"),)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    deal_room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False
    )
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    # open | confirmed | dismissed
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ManagementQuestionModel(Base):
    """A question for management, generated from evidence (a discrepancy, red flag or
    adjustment) or written by an analyst. Generation never overwrites an existing question;
    ``generated_text`` keeps the wording as first generated."""

    __tablename__ = "management_questions"
    __table_args__ = (
        Index("uq_management_questions_deal_signature", "deal_room_id", "signature", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    deal_room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Identifies the evidence it came from; NULL for analyst-written questions.
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # discrepancy | red_flag | adjustment | manual
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source_ref: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    topic: Mapped[str] = mapped_column(String(32), nullable=False)
    # high | medium | low
    priority: Mapped[str] = mapped_column(String(8), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    generated_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # [{"document_name", "document_id", "locator", "excerpt"}]: what the question rests on.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    # draft | ready | sent | answered | closed | dismissed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class VectorChunkModel(Base):
    __tablename__ = "vector_chunks"
    __table_args__ = (Index("ix_vector_chunks_document_id", "document_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(String, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSION), nullable=False)


__all__ = [
    "EMBEDDING_DIMENSION",
    "ActivityEventModel",
    "AdjustmentDecisionModel",
    "AuditLogModel",
    "OrganizationMemberModel",
    "OrganizationModel",
    "DealAnalysisModel",
    "DealRoomMemberModel",
    "DealRoomModel",
    "DiscrepancyModel",
    "DocumentModel",
    "EbitdaAdjustmentModel",
    "EbitdaBridgeModel",
    "FactReviewModel",
    "FinancialFactModel",
    "JobModel",
    "ManagementQuestionModel",
    "RedFlagReviewModel",
    "UserModel",
    "VectorChunkModel",
]
