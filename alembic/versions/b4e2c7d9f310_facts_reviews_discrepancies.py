"""financial facts, fact reviews and discrepancies

Phase 3-5 tables: ``financial_facts`` (canonical figures with provenance, never modified),
``fact_reviews`` (append-only analyst decisions) and ``discrepancies`` (cross-document
disagreements and their resolutions).

Existing documents get facts by running ``python -m pe_analyst.evidence.backfill`` after the
upgrade (documents processed before Phase 2 have no extraction and must be uploaded again).

Revision ID: b4e2c7d9f310
Revises: a91c6e4f2d08
Create Date: 2026-12-11 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e2c7d9f310"
down_revision: str | Sequence[str] | None = "a91c6e4f2d08"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""

    op.create_table(
        "financial_facts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "organization_id", sa.String(length=36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "document_id", sa.String(length=64),
            sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("raw_label", sa.String(length=512), nullable=False),
        sa.Column("reported_value", sa.Float(), nullable=False),
        sa.Column("raw_text", sa.String(length=128), nullable=False),
        sa.Column("scale", sa.String(length=16), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("period_label", sa.String(length=32), nullable=True),
        sa.Column("period_type", sa.String(length=8), nullable=True),
        sa.Column("fiscal_year", sa.Integer(), nullable=True),
        sa.Column("basis", sa.String(length=16), nullable=True),
        sa.Column("basis_source", sa.String(length=16), nullable=True),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="consolidated"),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("table_id", sa.String(length=16), nullable=True),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("processor_version", sa.String(length=32), nullable=True),
        sa.Column("classification", sa.String(length=16), nullable=False),
        sa.Column("derived_from", sa.JSON(), nullable=True),
        sa.Column("formula", sa.String(length=128), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.alter_column("financial_facts", "scope", server_default=None)
    op.create_index("ix_financial_facts_document_id", "financial_facts", ["document_id"])
    op.create_index(
        "ix_financial_facts_org_metric_period",
        "financial_facts",
        ["organization_id", "metric", "period_label"],
    )

    op.create_table(
        "fact_reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "fact_id", sa.String(length=36),
            sa.ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "organization_id", sa.String(length=36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("reviewer_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("corrected_value", sa.Float(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_fact_reviews_fact_id", "fact_reviews", ["fact_id"])

    op.create_table(
        "discrepancies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "organization_id", sa.String(length=36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "deal_room_id", sa.String(length=36),
            sa.ForeignKey("deal_rooms.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("signature", sa.String(length=64), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("period_label", sa.String(length=32), nullable=False),
        sa.Column(
            "fact_a_id", sa.String(length=36),
            sa.ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "fact_b_id", sa.String(length=36),
            sa.ForeignKey("financial_facts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("value_a", sa.Float(), nullable=False),
        sa.Column("value_b", sa.Float(), nullable=False),
        sa.Column("difference", sa.Float(), nullable=False),
        sa.Column("pct_difference", sa.Float(), nullable=True),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("resolution", sa.String(length=16), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_by", sa.String(length=36), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_discrepancies_deal_room_id", "discrepancies", ["deal_room_id"])
    op.create_index(
        "uq_discrepancies_deal_signature", "discrepancies", ["deal_room_id", "signature"],
        unique=True,
    )


def downgrade() -> None:
    """Downgrade schema. Facts, reviews and resolutions are lost."""

    op.drop_index("uq_discrepancies_deal_signature", table_name="discrepancies")
    op.drop_index("ix_discrepancies_deal_room_id", table_name="discrepancies")
    op.drop_table("discrepancies")
    op.drop_index("ix_fact_reviews_fact_id", table_name="fact_reviews")
    op.drop_table("fact_reviews")
    op.drop_index("ix_financial_facts_org_metric_period", table_name="financial_facts")
    op.drop_index("ix_financial_facts_document_id", table_name="financial_facts")
    op.drop_table("financial_facts")
