"""Request/response contracts for the auth API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)


ORG_ADMIN_ROLES = frozenset({"owner", "admin"})


class NoActiveOrganizationError(RuntimeError):
    """Tenant data was requested for a user with no active organization. This is a
    programming error (the auth dependency always sets one), never a client error."""


class UserPublic(BaseModel):
    """The requesting user, as seen by the rest of the app.

    ``role`` is the platform role. ``organization_id`` is the organization this request acts
    in, and ``organization_role`` the user's role there; both are set by
    ``get_current_user`` and are what decides access to tenant data.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    email: str
    role: str
    organization_id: str | None = None
    organization_role: str | None = None

    @property
    def is_org_admin(self) -> bool:
        return self.organization_role in ORG_ADMIN_ROLES

    def require_organization(self) -> str:
        if not self.organization_id:
            raise NoActiveOrganizationError(f"User {self.id} has no active organization")
        return self.organization_id


class Token(BaseModel):
    model_config = ConfigDict(frozen=True)

    access_token: str
    token_type: str = "bearer"


__all__ = [
    "ORG_ADMIN_ROLES",
    "NoActiveOrganizationError",
    "Token",
    "UserCreate",
    "UserPublic",
]
