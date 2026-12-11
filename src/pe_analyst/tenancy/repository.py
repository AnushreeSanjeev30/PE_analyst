"""Organizations (tenants) and their members.

Rules enforced here:

* Every user belongs to at least one organization. Registration creates a personal one.
* Owners and admins manage members. Only an owner can grant, change or remove the
  ``owner`` role.
* An organization always keeps at least one owner.
* Removing someone from an organization also removes them from that organization's deals.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from pe_analyst.db.models import (
    DealRoomMemberModel,
    DealRoomModel,
    OrganizationMemberModel,
    OrganizationModel,
    UserModel,
)

ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_MEMBER = "member"
ORG_ROLES = (ROLE_OWNER, ROLE_ADMIN, ROLE_MEMBER)


class OrganizationError(ValueError):
    """A request the caller could fix: unknown email, duplicate member, last owner, ..."""


class OrganizationPermissionError(PermissionError):
    """The caller's role in the organization does not allow this change."""


@dataclass(slots=True, frozen=True)
class Membership:
    organization_id: str
    organization_name: str
    role: str


@dataclass(slots=True, frozen=True)
class OrgMember:
    user_id: str
    email: str
    role: str


def personal_organization_name(email: str) -> str:
    return f"{email.split('@', 1)[0]}'s workspace"


class OrganizationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------
    # Organizations
    # ------------------------------------------------------------------

    def create(self, name: str, owner_id: str, *, commit: bool = True) -> OrganizationModel:
        organization = OrganizationModel(name=name.strip())
        self.session.add(organization)
        self.session.flush()
        self.session.add(
            OrganizationMemberModel(
                organization_id=organization.id, user_id=owner_id, role=ROLE_OWNER
            )
        )
        if commit:
            self.session.commit()
            self.session.refresh(organization)
        return organization

    def register_user(self, email: str, hashed_password: str, role: str = "analyst") -> UserModel:
        """Create a user and their personal organization in one transaction."""

        user = UserModel(email=email, hashed_password=hashed_password, role=role)
        self.session.add(user)
        self.session.flush()
        self.create(personal_organization_name(email), user.id, commit=False)
        self.session.commit()
        self.session.refresh(user)
        return user

    def memberships(self, user_id: str) -> list[Membership]:
        """The user's organizations, the one they joined first leading."""

        rows = self.session.execute(
            select(OrganizationModel, OrganizationMemberModel.role)
            .join(
                OrganizationMemberModel,
                OrganizationMemberModel.organization_id == OrganizationModel.id,
            )
            .where(OrganizationMemberModel.user_id == user_id)
            .order_by(OrganizationMemberModel.joined_at, OrganizationModel.created_at)
        ).all()
        return [Membership(org.id, org.name, role) for org, role in rows]

    def role_of(self, organization_id: str, user_id: str) -> str | None:
        member = self.session.get(OrganizationMemberModel, (organization_id, user_id))
        return member.role if member is not None else None

    def get(self, organization_id: str) -> OrganizationModel | None:
        return self.session.get(OrganizationModel, organization_id)

    # ------------------------------------------------------------------
    # Members
    # ------------------------------------------------------------------

    def members(self, organization_id: str) -> list[OrgMember]:
        rows = self.session.execute(
            select(UserModel, OrganizationMemberModel.role)
            .join(OrganizationMemberModel, OrganizationMemberModel.user_id == UserModel.id)
            .where(OrganizationMemberModel.organization_id == organization_id)
            .order_by(UserModel.email)
        ).all()
        return [OrgMember(user.id, user.email, role) for user, role in rows]

    def add_member(
        self, organization_id: str, email: str, role: str, *, actor_role: str
    ) -> OrgMember:
        self._check_role(role)
        self._check_may_assign(actor_role, role)
        user = self.session.execute(
            select(UserModel).where(func.lower(UserModel.email) == email.strip().lower())
        ).scalar_one_or_none()
        if user is None:
            raise OrganizationError(
                f"No account exists for {email}. Ask them to register first, then add them."
            )
        if self.role_of(organization_id, user.id) is not None:
            raise OrganizationError(f"{email} is already a member of this organization.")
        self.session.add(
            OrganizationMemberModel(organization_id=organization_id, user_id=user.id, role=role)
        )
        self.session.commit()
        return OrgMember(user.id, user.email, role)

    def change_role(
        self, organization_id: str, user_id: str, role: str, *, actor_role: str
    ) -> OrgMember:
        self._check_role(role)
        member = self._member_or_error(organization_id, user_id)
        self._check_may_assign(actor_role, member.role)
        self._check_may_assign(actor_role, role)
        if member.role == ROLE_OWNER and role != ROLE_OWNER:
            self._check_not_last_owner(organization_id)
        member.role = role
        self.session.commit()
        user = self.session.get(UserModel, user_id)
        return OrgMember(user_id, user.email if user else "", role)

    def remove_member(
        self, organization_id: str, user_id: str, *, actor_id: str, actor_role: str
    ) -> None:
        """Remove a member. Anyone may leave; removing someone else needs owner/admin."""

        member = self._member_or_error(organization_id, user_id)
        if user_id != actor_id:
            self._check_may_assign(actor_role, member.role)
        if member.role == ROLE_OWNER:
            self._check_not_last_owner(organization_id)
        room_ids = select(DealRoomModel.id).where(
            DealRoomModel.organization_id == organization_id
        )
        self.session.execute(
            delete(DealRoomMemberModel).where(
                DealRoomMemberModel.user_id == user_id,
                DealRoomMemberModel.deal_room_id.in_(room_ids),
            )
        )
        self.session.delete(member)
        self.session.commit()

    # ------------------------------------------------------------------
    # Guards
    # ------------------------------------------------------------------

    def _member_or_error(self, organization_id: str, user_id: str) -> OrganizationMemberModel:
        member = self.session.get(OrganizationMemberModel, (organization_id, user_id))
        if member is None:
            raise OrganizationError("That user is not a member of this organization.")
        return member

    def _check_not_last_owner(self, organization_id: str) -> None:
        owners = self.session.execute(
            select(func.count())
            .select_from(OrganizationMemberModel)
            .where(
                OrganizationMemberModel.organization_id == organization_id,
                OrganizationMemberModel.role == ROLE_OWNER,
            )
        ).scalar_one()
        if owners <= 1:
            raise OrganizationError(
                "An organization needs at least one owner. Make someone else an owner first."
            )

    @staticmethod
    def _check_role(role: str) -> None:
        if role not in ORG_ROLES:
            raise OrganizationError(f"Role must be one of: {', '.join(ORG_ROLES)}.")

    @staticmethod
    def _check_may_assign(actor_role: str, target_role: str) -> None:
        if actor_role not in (ROLE_OWNER, ROLE_ADMIN):
            raise OrganizationPermissionError(
                "Only organization owners and admins can manage members."
            )
        if target_role == ROLE_OWNER and actor_role != ROLE_OWNER:
            raise OrganizationPermissionError("Only an owner can grant or change the owner role.")


__all__ = [
    "ORG_ROLES",
    "ROLE_ADMIN",
    "ROLE_MEMBER",
    "ROLE_OWNER",
    "Membership",
    "OrgMember",
    "OrganizationError",
    "OrganizationPermissionError",
    "OrganizationRepository",
    "personal_organization_name",
]
