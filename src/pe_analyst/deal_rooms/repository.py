"""Persistence and access rules for deal rooms.

A deal room is the unit of sharing inside an organization. Its owner and its members can read
every document and analysis filed in it. Only the owner or an organization owner/admin can
change who the members are, edit it, archive it or delete it. Anything not filed in a room stays
private to the user who created it. Organization owners and admins can see every room in their
organization.

No room is ever visible outside its organization.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import (
    DealAnalysisModel,
    DealRoomMemberModel,
    DealRoomModel,
    DocumentModel,
    OrganizationMemberModel,
    UserModel,
)

# The stages a deal moves through. Archiving is separate (``archived_at``), so an archived deal
# keeps its stage and returns to it when reopened.
DEAL_STATUSES = ("screening", "diligence", "ic_review", "closed_won", "closed_lost")


@dataclass(slots=True)
class RoomMember:
    user_id: str
    email: str
    # "owner" | "member"
    role: str


class DealRoomError(ValueError):
    """A request the caller could fix: unknown email, duplicate member, and so on."""


def accessible_room_ids(session: Session, user: UserPublic) -> set[str]:
    """Ids of the rooms ``user`` may open in their active organization: rooms they own or are
    a member of, or every room in the organization for its owners and admins."""

    organization_id = user.require_organization()
    in_org = select(DealRoomModel.id).where(DealRoomModel.organization_id == organization_id)
    if user.is_org_admin:
        return set(session.execute(in_org).scalars())
    owned = session.execute(in_org.where(DealRoomModel.owner_id == user.id)).scalars()
    joined = session.execute(
        select(DealRoomMemberModel.deal_room_id)
        .join(DealRoomModel, DealRoomModel.id == DealRoomMemberModel.deal_room_id)
        .where(
            DealRoomMemberModel.user_id == user.id,
            DealRoomModel.organization_id == organization_id,
        )
    ).scalars()
    return set(owned) | set(joined)


def _now() -> datetime:
    return datetime.now(UTC)


class DealRoomRepository:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.activity = ActivityRepository(session)

    # ------------------------------------------------------------------
    # Rooms
    # ------------------------------------------------------------------

    def create(
        self,
        name: str,
        description: str | None,
        owner: UserPublic,
        *,
        company_name: str | None = None,
        sector: str | None = None,
        status: str = DEAL_STATUSES[0],
    ) -> DealRoomModel:
        self._check_status(status)
        room = DealRoomModel(
            organization_id=owner.require_organization(),
            name=name.strip(),
            description=description,
            company_name=company_name,
            sector=sector,
            status=status,
            owner_id=owner.id,
        )
        self.session.add(room)
        self.session.flush()
        self.activity.record(owner, "deal.created", "deal", room.id, deal_room_id=room.id)
        self.session.commit()
        self.session.refresh(room)
        return room

    def get(self, room_id: str, user: UserPublic) -> DealRoomModel | None:
        """The room, or None when it doesn't exist or ``user`` has no access to it."""

        room = self.session.get(DealRoomModel, room_id)
        if room is None or room.id not in accessible_room_ids(self.session, user):
            return None
        return room

    def list_for(
        self,
        user: UserPublic,
        *,
        include_archived: bool = False,
        status: str | None = None,
    ) -> list[DealRoomModel]:
        ids = accessible_room_ids(self.session, user)
        if not ids:
            return []
        statement = (
            select(DealRoomModel)
            .where(DealRoomModel.id.in_(ids))
            .order_by(DealRoomModel.created_at.desc())
        )
        if not include_archived:
            statement = statement.where(DealRoomModel.archived_at.is_(None))
        if status is not None:
            statement = statement.where(DealRoomModel.status == status)
        return list(self.session.execute(statement).scalars())

    @staticmethod
    def can_manage(room: DealRoomModel, user: UserPublic) -> bool:
        return room.organization_id == user.organization_id and (
            user.is_org_admin or room.owner_id == user.id
        )

    def update(
        self,
        room: DealRoomModel,
        actor: UserPublic,
        *,
        name: str | None = None,
        description: str | None = None,
        company_name: str | None = None,
        sector: str | None = None,
        status: str | None = None,
    ) -> None:
        """Change the fields that are not None, and record what changed."""

        changes: dict[str, dict[str, str | None]] = {}
        for field, value in (
            ("name", name.strip() if name is not None else None),
            ("description", description),
            ("company_name", company_name),
            ("sector", sector),
            ("status", status),
        ):
            if value is None or getattr(room, field) == value:
                continue
            if field == "status":
                self._check_status(value)
            changes[field] = {"from": getattr(room, field), "to": value}
            setattr(room, field, value)
        if changes:
            verb = "deal.status_changed" if set(changes) == {"status"} else "deal.updated"
            self.activity.record(
                actor, verb, "deal", room.id, deal_room_id=room.id, details=changes
            )
        self.session.commit()

    def set_archived(self, room: DealRoomModel, actor: UserPublic, archived: bool) -> None:
        """Archive or reopen. Archived rooms drop out of the default list but stay readable."""

        if (room.archived_at is not None) == archived:
            return
        room.archived_at = _now() if archived else None
        self.activity.record(
            actor,
            "deal.archived" if archived else "deal.reopened",
            "deal",
            room.id,
            deal_room_id=room.id,
        )
        self.session.commit()

    @staticmethod
    def _check_status(status: str) -> None:
        if status not in DEAL_STATUSES:
            raise DealRoomError(f"Status must be one of: {', '.join(DEAL_STATUSES)}.")

    def delete(self, room: DealRoomModel, actor: UserPublic) -> None:
        """Delete the room. Its documents and analyses are kept and revert to their owners."""

        self.activity.record(
            actor, "deal.deleted", "deal", room.id, deal_room_id=room.id,
            details={"name": room.name},
        )
        self.session.execute(
            update(DocumentModel)
            .where(DocumentModel.deal_room_id == room.id)
            .values(deal_room_id=None)
        )
        self.session.execute(
            update(DealAnalysisModel)
            .where(DealAnalysisModel.deal_room_id == room.id)
            .values(deal_room_id=None)
        )
        self.session.execute(
            delete(DealRoomMemberModel).where(DealRoomMemberModel.deal_room_id == room.id)
        )
        self.session.delete(room)
        self.session.commit()

    def counts(self, room_ids: list[str]) -> dict[str, dict[str, int]]:
        """Document, analysis and member counts per room, for the list view."""

        result = {
            room_id: {"documents": 0, "analyses": 0, "members": 1} for room_id in room_ids
        }
        if not room_ids:
            return result
        for key, model, column in (
            ("documents", DocumentModel, DocumentModel.deal_room_id),
            ("analyses", DealAnalysisModel, DealAnalysisModel.deal_room_id),
            ("members", DealRoomMemberModel, DealRoomMemberModel.deal_room_id),
        ):
            rows = self.session.execute(
                select(column, func.count()).select_from(model).where(column.in_(room_ids))
                .group_by(column)
            ).all()
            for room_id, count in rows:
                # The owner is not stored as a member row, hence the starting 1.
                if room_id is None:
                    continue
                result[room_id][key] = count + (1 if key == "members" else 0)
        return result

    # ------------------------------------------------------------------
    # Members
    # ------------------------------------------------------------------

    def members(self, room: DealRoomModel) -> list[RoomMember]:
        owner = self.session.get(UserModel, room.owner_id)
        members = [
            RoomMember(room.owner_id, owner.email if owner else "(deleted user)", "owner")
        ]
        rows = self.session.execute(
            select(UserModel)
            .join(DealRoomMemberModel, DealRoomMemberModel.user_id == UserModel.id)
            .where(DealRoomMemberModel.deal_room_id == room.id)
            .order_by(UserModel.email)
        ).scalars()
        members.extend(RoomMember(user.id, user.email, "member") for user in rows)
        return members

    def add_member(self, room: DealRoomModel, email: str, actor: UserPublic) -> RoomMember:
        """Add a member. They must already belong to the room's organization: a deal never
        shares anything with someone outside it."""

        user = self.session.execute(
            select(UserModel).where(func.lower(UserModel.email) == email.strip().lower())
        ).scalar_one_or_none()
        if user is None:
            raise DealRoomError(
                f"No account exists for {email}. Ask them to register first, then add them."
            )
        if user.id == room.owner_id:
            raise DealRoomError(f"{email} already owns this deal.")
        in_org = self.session.get(OrganizationMemberModel, (room.organization_id, user.id))
        if in_org is None:
            raise DealRoomError(
                f"{email} is not a member of this organization. "
                "Add them to the organization first, then to the deal."
            )
        existing = self.session.get(DealRoomMemberModel, (room.id, user.id))
        if existing is not None:
            raise DealRoomError(f"{email} is already on this deal.")
        self.session.add(DealRoomMemberModel(deal_room_id=room.id, user_id=user.id))
        self.activity.record(
            actor, "deal.member_added", "user", user.id, deal_room_id=room.id,
            details={"email": user.email},
        )
        self.session.commit()
        return RoomMember(user.id, user.email, "member")

    def remove_member(self, room: DealRoomModel, user_id: str, actor: UserPublic) -> bool:
        member = self.session.get(DealRoomMemberModel, (room.id, user_id))
        if member is None:
            return False
        self.session.delete(member)
        self.activity.record(
            actor,
            "deal.member_left" if user_id == actor.id else "deal.member_removed",
            "user",
            user_id,
            deal_room_id=room.id,
        )
        self.session.commit()
        return True


__all__ = [
    "DEAL_STATUSES",
    "DealRoomError",
    "DealRoomRepository",
    "RoomMember",
    "accessible_room_ids",
]
