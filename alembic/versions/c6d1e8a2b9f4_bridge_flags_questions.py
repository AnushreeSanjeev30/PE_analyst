"""EBITDA bridges, adjustment decisions, red flag reviews and management questions

Phase 6-8 tables: ``ebitda_bridges`` and ``ebitda_adjustments`` (management's bridges as
written, never modified), ``adjustment_decisions`` (append-only analyst decisions),
``red_flag_reviews`` (append-only flag dispositions) and ``management_questions``.

Existing documents get their bridges by running ``python -m pe_analyst.evidence.backfill``
after the upgrade.

Revision ID: c6d1e8a2b9f4
Revises: b4e2c7d9f310
Create Date: 2026-12-14 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6d1e8a2b9f4"
down_revision: str | Sequence[str] | None = "b4e2c7d9f310"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _org() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "organization_id", sa.String(length=36),
        sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )


def _deal() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "deal_room_id", sa.String(length=36),
        sa.ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False,
    )


def _document() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "document_id", sa.String(length=64),
        sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )


def upgrade() -> None:
    """Upgrade schema."""

    op.create_table(
        "ebitda_bridges",
        sa.Column("id", sa.String(length=36), primary_key=True),
        _org(),
        _document(),
        sa.Column("period_label", sa.String(length=32), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=True),
        sa.Column("start_label", sa.String(length=512), nullable=False),
        sa.Column("start_value", sa.Float(), nullable=False),
        sa.Column("end_label", sa.String(length=512), nullable=False),
        sa.Column("end_value", sa.Float(), nullable=False),
        sa.Column("scale", sa.String(length=16), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("table_id", sa.String(length=16), nullable=True),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ebitda_bridges_document_id", "ebitda_bridges", ["document_id"])

    op.create_table(
        "ebitda_adjustments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        _org(),
        _document(),
        sa.Column(
            "bridge_id", sa.String(length=36),
            sa.ForeignKey("ebitda_bridges.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=512), nullable=False),
        sa.Column("item_key", sa.String(length=255), nullable=False),
        sa.Column("reported_amount", sa.Float(), nullable=False),
        sa.Column("raw_text", sa.String(length=128), nullable=False),
        sa.Column("scale", sa.String(length=16), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("period_label", sa.String(length=32), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ebitda_adjustments_document_id", "ebitda_adjustments", ["document_id"])
    op.create_index("ix_ebitda_adjustments_bridge_id", "ebitda_adjustments", ["bridge_id"])

    op.create_table(
        "adjustment_decisions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        _org(),
        _deal(),
        sa.Column("period_label", sa.String(length=32), nullable=False),
        sa.Column("item_key", sa.String(length=255), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Float(), nullable=True),
        sa.Column("label", sa.String(length=512), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_adjustment_decisions_deal_period", "adjustment_decisions",
        ["deal_room_id", "period_label"],
    )

    op.create_table(
        "red_flag_reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        _org(),
        _deal(),
        sa.Column("signature", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("reviewer_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_red_flag_reviews_deal_signature", "red_flag_reviews", ["deal_room_id", "signature"]
    )

    op.create_table(
        "management_questions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        _org(),
        _deal(),
        sa.Column("signature", sa.String(length=64), nullable=True),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.JSON(), nullable=False),
        sa.Column("topic", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=8), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("generated_text", sa.Text(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("updated_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_management_questions_deal_room_id", "management_questions", ["deal_room_id"]
    )
    op.create_index(
        "uq_management_questions_deal_signature", "management_questions",
        ["deal_room_id", "signature"], unique=True,
    )


def downgrade() -> None:
    """Downgrade schema. Bridges, decisions, flag reviews and questions are lost."""

    op.drop_index("uq_management_questions_deal_signature", table_name="management_questions")
    op.drop_index("ix_management_questions_deal_room_id", table_name="management_questions")
    op.drop_table("management_questions")
    op.drop_index("ix_red_flag_reviews_deal_signature", table_name="red_flag_reviews")
    op.drop_table("red_flag_reviews")
    op.drop_index("ix_adjustment_decisions_deal_period", table_name="adjustment_decisions")
    op.drop_table("adjustment_decisions")
    op.drop_index("ix_ebitda_adjustments_bridge_id", table_name="ebitda_adjustments")
    op.drop_index("ix_ebitda_adjustments_document_id", table_name="ebitda_adjustments")
    op.drop_table("ebitda_adjustments")
    op.drop_index("ix_ebitda_bridges_document_id", table_name="ebitda_bridges")
    op.drop_table("ebitda_bridges")
