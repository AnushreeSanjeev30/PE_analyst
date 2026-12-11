"""organizations and tenancy

Adds organizations (tenants), organization members and activity events; puts every deal room,
document and analysis in an organization; adds deal metadata (company, sector, stage,
archive); and adds the foreign keys the schema never had.

Data migration (chosen: one organization per existing user):

* Every existing user gets a personal organization and owns it. A platform ``admin`` gets no
  wider access: the role no longer reaches into any organization's data.
* Each deal room, document and analysis moves into its owner's organization.
* Links that would now cross organizations are removed, never kept half-working:
  - deal room members who are not the room owner (each user is alone in their organization),
  - documents and analyses filed in a room owned by someone else (they become private to
    their owner again).
  Each removal is written to ``activity_events`` with ``details.reason = "tenancy migration"``,
  so nothing disappears without a trace.
* Rows that point at a user or room that no longer exists: dangling room/document references
  are cleared; rows whose *owner* no longer exists stop the migration with an error instead of
  being guessed at.

Downgrade drops the new tables and columns. Links removed by the upgrade are not restored; they
remain listed in ``activity_events`` until that table is dropped by the downgrade itself.

Revision ID: e7a1c3f9b204
Revises: d52e0fb8a341
Create Date: 2026-12-10 21:00:00.000000

"""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7a1c3f9b204"
down_revision: str | Sequence[str] | None = "d52e0fb8a341"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASON = "tenancy migration"

# Lightweight table handles for the data migration (independent of the ORM models, which may
# change after this migration is written).
_users = sa.table("users", sa.column("id"), sa.column("email"))
_orgs = sa.table("organizations", sa.column("id"), sa.column("name"), sa.column("created_at"))
_org_members = sa.table(
    "organization_members",
    sa.column("organization_id"),
    sa.column("user_id"),
    sa.column("role"),
    sa.column("joined_at"),
)
_events = sa.table(
    "activity_events",
    sa.column("organization_id"),
    sa.column("deal_room_id"),
    sa.column("actor_id"),
    sa.column("verb"),
    sa.column("object_type"),
    sa.column("object_id"),
    sa.column("details", sa.JSON),
    sa.column("created_at"),
)

_TENANT_TABLES = ("deal_rooms", "documents", "deal_analyses")


def _create_tables() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "organization_members",
        sa.Column(
            "organization_id",
            sa.String(length=36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_organization_members_user_id", "organization_members", ["user_id"])
    op.create_table(
        "activity_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.String(length=36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("deal_room_id", sa.String(length=36), nullable=True),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("verb", sa.String(length=64), nullable=False),
        sa.Column("object_type", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.String(length=64), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_activity_events_org_deal", "activity_events", ["organization_id", "deal_room_id"]
    )


def _add_columns() -> None:
    for table in _TENANT_TABLES:
        op.add_column(table, sa.Column("organization_id", sa.String(length=36), nullable=True))
    op.add_column("deal_rooms", sa.Column("company_name", sa.String(length=255), nullable=True))
    op.add_column("deal_rooms", sa.Column("sector", sa.String(length=128), nullable=True))
    op.add_column(
        "deal_rooms",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="screening"),
    )
    op.add_column(
        "deal_rooms", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "deal_rooms", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True)
    )
    # The default only existed to fill current rows; the application sets it from now on.
    op.alter_column("deal_rooms", "status", server_default=None)


def _refuse_orphaned_owners(bind: sa.Connection) -> None:
    problems = []
    for table in _TENANT_TABLES:
        count = bind.execute(
            sa.text(
                f"SELECT count(*) FROM {table} t "  # noqa: S608 - fixed table names
                "WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.owner_id)"
            )
        ).scalar_one()
        if count:
            problems.append(f"{table}: {count}")
    if problems:
        raise RuntimeError(
            "Rows owned by users that no longer exist; cannot assign them an organization. "
            "Reassign or delete them, then run the migration again. ("
            + ", ".join(problems)
            + ")"
        )


def _clear_dangling_references(bind: sa.Connection) -> None:
    bind.execute(
        sa.text(
            "DELETE FROM deal_room_members m WHERE "
            "NOT EXISTS (SELECT 1 FROM deal_rooms r WHERE r.id = m.deal_room_id) "
            "OR NOT EXISTS (SELECT 1 FROM users u WHERE u.id = m.user_id)"
        )
    )
    for table in ("documents", "deal_analyses"):
        bind.execute(
            sa.text(
                f"UPDATE {table} t SET deal_room_id = NULL "  # noqa: S608 - fixed table names
                "WHERE deal_room_id IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM deal_rooms r WHERE r.id = t.deal_room_id)"
            )
        )
    bind.execute(
        sa.text(
            "UPDATE deal_analyses a SET document_id = NULL "
            "WHERE document_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM documents d WHERE d.id = a.document_id)"
        )
    )


def _create_personal_organizations(bind: sa.Connection, now: datetime) -> None:
    for user_id, email in bind.execute(sa.select(_users.c.id, _users.c.email)).all():
        organization_id = str(uuid4())
        bind.execute(
            _orgs.insert().values(
                id=organization_id,
                name=f"{email.split('@', 1)[0]}'s workspace",
                created_at=now,
            )
        )
        bind.execute(
            _org_members.insert().values(
                organization_id=organization_id, user_id=user_id, role="owner", joined_at=now
            )
        )


def _backfill_organization_ids(bind: sa.Connection) -> None:
    # Each user has exactly one membership at this point: their personal organization.
    for table in _TENANT_TABLES:
        bind.execute(
            sa.text(
                f"UPDATE {table} t SET organization_id = m.organization_id "  # noqa: S608
                "FROM organization_members m WHERE m.user_id = t.owner_id"
            )
        )


def _remove_cross_organization_links(bind: sa.Connection, now: datetime) -> None:
    def log(organization_id: str, room_id: str, actor_id: str, verb: str, kind: str,
            object_id: str) -> None:
        bind.execute(
            _events.insert().values(
                organization_id=organization_id,
                deal_room_id=room_id,
                actor_id=actor_id,
                verb=verb,
                object_type=kind,
                object_id=object_id,
                details={"reason": _REASON},
                created_at=now,
            )
        )

    # Room members outside the room's organization. Logged in the room's organization.
    members = bind.execute(
        sa.text(
            "SELECT m.deal_room_id, m.user_id, r.organization_id, r.owner_id "
            "FROM deal_room_members m JOIN deal_rooms r ON r.id = m.deal_room_id "
            "WHERE NOT EXISTS (SELECT 1 FROM organization_members om "
            "WHERE om.organization_id = r.organization_id AND om.user_id = m.user_id)"
        )
    ).all()
    for room_id, user_id, organization_id, owner_id in members:
        log(organization_id, room_id, owner_id, "deal.member_removed", "user", user_id)
    bind.execute(
        sa.text(
            "DELETE FROM deal_room_members m USING deal_rooms r "
            "WHERE r.id = m.deal_room_id AND NOT EXISTS (SELECT 1 FROM organization_members om "
            "WHERE om.organization_id = r.organization_id AND om.user_id = m.user_id)"
        )
    )

    # Documents and analyses filed in a room of another organization. Logged in the item's
    # own organization, since that is where its owner will look.
    for table, kind in (("documents", "document"), ("deal_analyses", "analysis")):
        rows = bind.execute(
            sa.text(
                f"SELECT t.id, t.deal_room_id, t.organization_id, t.owner_id "  # noqa: S608
                f"FROM {table} t JOIN deal_rooms r ON r.id = t.deal_room_id "
                "WHERE r.organization_id <> t.organization_id"
            )
        ).all()
        for object_id, room_id, organization_id, owner_id in rows:
            log(organization_id, room_id, owner_id, f"{kind}.removed_from_deal", kind, object_id)
        bind.execute(
            sa.text(
                f"UPDATE {table} t SET deal_room_id = NULL FROM deal_rooms r "  # noqa: S608
                "WHERE r.id = t.deal_room_id AND r.organization_id <> t.organization_id"
            )
        )


def _add_constraints() -> None:
    for table in _TENANT_TABLES:
        op.alter_column(table, "organization_id", nullable=False)
        op.create_foreign_key(
            f"{table}_organization_id_fkey",
            table,
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
        op.create_foreign_key(
            f"{table}_owner_id_fkey", table, "users", ["owner_id"], ["id"], ondelete="RESTRICT"
        )
    for table in ("documents", "deal_analyses"):
        op.create_foreign_key(
            f"{table}_deal_room_id_fkey",
            table,
            "deal_rooms",
            ["deal_room_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_foreign_key(
        "deal_analyses_document_id_fkey",
        "deal_analyses",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "deal_room_members_deal_room_id_fkey",
        "deal_room_members",
        "deal_rooms",
        ["deal_room_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "deal_room_members_user_id_fkey",
        "deal_room_members",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    """Upgrade schema."""

    bind = op.get_bind()
    now = datetime.now(UTC)
    _create_tables()
    _add_columns()
    _refuse_orphaned_owners(bind)
    _clear_dangling_references(bind)
    _create_personal_organizations(bind, now)
    _backfill_organization_ids(bind)
    _remove_cross_organization_links(bind, now)
    _add_constraints()


def downgrade() -> None:
    """Downgrade schema. Links removed by the upgrade are not restored."""

    op.drop_constraint("deal_room_members_user_id_fkey", "deal_room_members", type_="foreignkey")
    op.drop_constraint(
        "deal_room_members_deal_room_id_fkey", "deal_room_members", type_="foreignkey"
    )
    op.drop_constraint("deal_analyses_document_id_fkey", "deal_analyses", type_="foreignkey")
    for table in ("documents", "deal_analyses"):
        op.drop_constraint(f"{table}_deal_room_id_fkey", table, type_="foreignkey")
    for table in _TENANT_TABLES:
        op.drop_constraint(f"{table}_owner_id_fkey", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_organization_id", table_name=table)
        op.drop_constraint(f"{table}_organization_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "organization_id")
    for column in ("updated_at", "archived_at", "status", "sector", "company_name"):
        op.drop_column("deal_rooms", column)
    op.drop_index("ix_activity_events_org_deal", table_name="activity_events")
    op.drop_table("activity_events")
    op.drop_index("ix_organization_members_user_id", table_name="organization_members")
    op.drop_table("organization_members")
    op.drop_table("organizations")
