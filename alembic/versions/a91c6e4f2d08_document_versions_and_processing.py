"""document versions, storage and processing status

Adds to ``documents``: version family, content hash (duplicate detection), MIME type and size,
storage key, processing status/error/processor, and classification.

Existing documents were processed synchronously at upload, so they are backfilled as
``processed`` version 1 of their own family, with the type left unclassified. Their originals
sit in UPLOAD_DIR under their stored file name, so that name becomes the storage key: the
local storage backend finds them unchanged. (With STORAGE_BACKEND=s3 these older originals
must be copied into the bucket under the same keys.)

Revision ID: a91c6e4f2d08
Revises: f3b8d2a61c57
Create Date: 2026-12-11 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a91c6e4f2d08"
down_revision: str | Sequence[str] | None = "f3b8d2a61c57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_COLUMNS = (
    "classification",
    "classification_method",
    "document_type",
    "processed_at",
    "processor_version",
    "processor",
    "error",
    "status",
    "storage_key",
    "size_bytes",
    "mime_type",
    "sha256",
    "version",
    "family_id",
)


def upgrade() -> None:
    """Upgrade schema."""

    op.add_column("documents", sa.Column("family_id", sa.String(length=64), nullable=True))
    op.add_column(
        "documents", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("documents", sa.Column("sha256", sa.String(length=64), nullable=True))
    op.add_column("documents", sa.Column("mime_type", sa.String(length=128), nullable=True))
    op.add_column("documents", sa.Column("size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("documents", sa.Column("storage_key", sa.String(length=512), nullable=True))
    op.add_column(
        "documents",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="processed"),
    )
    op.add_column("documents", sa.Column("error", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("processor", sa.String(length=64), nullable=True))
    op.add_column(
        "documents", sa.Column("processor_version", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "documents", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("documents", sa.Column("document_type", sa.String(length=64), nullable=True))
    op.add_column(
        "documents", sa.Column("classification_method", sa.String(length=16), nullable=True)
    )
    op.add_column("documents", sa.Column("classification", sa.JSON(), nullable=True))

    op.execute(
        "UPDATE documents SET family_id = id, storage_key = file_name, "
        "processor = 'pdf', processed_at = created_at"
    )
    op.alter_column("documents", "family_id", nullable=False)
    op.alter_column("documents", "storage_key", nullable=False)
    # The defaults only existed to fill current rows; the application sets them from now on.
    op.alter_column("documents", "version", server_default=None)
    op.alter_column("documents", "status", server_default=None)

    op.create_index("ix_documents_org_sha256", "documents", ["organization_id", "sha256"])
    op.create_index(
        "uq_documents_family_version", "documents", ["family_id", "version"], unique=True
    )


def downgrade() -> None:
    """Downgrade schema. Documents that never finished processing keep their rows but lose
    their status, so they look processed; delete them first if that matters."""

    op.drop_index("uq_documents_family_version", table_name="documents")
    op.drop_index("ix_documents_org_sha256", table_name="documents")
    for column in _NEW_COLUMNS:
        op.drop_column("documents", column)
