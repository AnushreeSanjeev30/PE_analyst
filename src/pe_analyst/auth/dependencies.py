"""FastAPI dependencies for authentication and role-based access control."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.session import get_db_session
from pe_analyst.tenancy.repository import OrganizationRepository

from .models import UserPublic
from .repository import UserRepository
from .security import InvalidTokenError, decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")

# Picks the organization a request acts in. Optional: without it, the organization the user
# joined first is used, which is the only one for most users.
ORGANIZATION_HEADER = "X-Organization-Id"


def get_authenticated_user(
    token: str = Depends(oauth2_scheme),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> UserPublic:
    """Resolve the bearer token into the requesting user, 401 on any failure.

    No organization is resolved. Use this only for endpoints that are not about tenant data,
    such as listing or creating organizations. Everything else uses ``get_current_user``.
    """

    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_access_token(token, settings)
    except InvalidTokenError as error:
        raise unauthorized from error

    user = UserRepository(session).get_by_id(payload.subject)
    if user is None:
        raise unauthorized
    return UserPublic(id=user.id, email=user.email, role=user.role)


def get_current_user(
    user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    organization_id: str | None = Header(  # noqa: B008
        default=None, alias=ORGANIZATION_HEADER
    ),
) -> UserPublic:
    """The requesting user, acting in one organization.

    The organization comes from the ``X-Organization-Id`` header, or else is the first one
    the user joined. 403 when the user is not a member of the requested organization, or of
    any organization.
    """

    repository = OrganizationRepository(session)
    if organization_id:
        role = repository.role_of(organization_id, user.id)
        if role is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "You are not a member of that organization"
            )
    else:
        memberships = repository.memberships(user.id)
        if not memberships:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Your account does not belong to any organization"
            )
        organization_id, role = memberships[0].organization_id, memberships[0].role
    return user.model_copy(
        update={"organization_id": organization_id, "organization_role": role}
    )


def require_role(*roles: str) -> Callable[[UserPublic], UserPublic]:
    """Dependency factory: 403s unless the current user's role is one of ``roles``."""

    def check(current_user: UserPublic = Depends(get_current_user)) -> UserPublic:  # noqa: B008
        if current_user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
        return current_user

    return check


__all__ = [
    "ORGANIZATION_HEADER",
    "get_authenticated_user",
    "get_current_user",
    "oauth2_scheme",
    "require_role",
]
