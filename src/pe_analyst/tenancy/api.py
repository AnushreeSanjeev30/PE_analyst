"""Organizations: list yours, create one, and manage who belongs to it."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from pe_analyst.auth.dependencies import get_authenticated_user
from pe_analyst.auth.models import UserPublic
from pe_analyst.db.session import get_db_session

from .repository import (
    ROLE_MEMBER,
    OrganizationError,
    OrganizationPermissionError,
    OrganizationRepository,
)

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class OrganizationSchema(BaseModel):
    id: str
    name: str
    # The caller's role in this organization.
    role: str


class OrgMemberAdd(BaseModel):
    email: EmailStr
    role: str = ROLE_MEMBER


class OrgMemberRoleUpdate(BaseModel):
    role: str


class OrgMemberSchema(BaseModel):
    user_id: str
    email: str
    role: str


def _role_or_404(repository: OrganizationRepository, organization_id: str, user: UserPublic) -> str:
    """The caller's role, or 404 so non-members cannot learn that the organization exists."""

    role = repository.role_of(organization_id, user.id)
    if role is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No organization found with id {organization_id}"
        )
    return role


def _translate(error: Exception) -> HTTPException:
    if isinstance(error, OrganizationPermissionError):
        return HTTPException(status.HTTP_403_FORBIDDEN, str(error))
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(error))


@router.get("", response_model=list[OrganizationSchema])
def list_organizations(
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> list[OrganizationSchema]:
    """The caller's organizations. The first is used when no X-Organization-Id is sent."""

    return [
        OrganizationSchema(id=m.organization_id, name=m.organization_name, role=m.role)
        for m in OrganizationRepository(session).memberships(current_user.id)
    ]


@router.post("", response_model=OrganizationSchema, status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: OrganizationCreate,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> OrganizationSchema:
    organization = OrganizationRepository(session).create(payload.name, current_user.id)
    return OrganizationSchema(id=organization.id, name=organization.name, role="owner")


@router.get("/{organization_id}/members", response_model=list[OrgMemberSchema])
def list_members(
    organization_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> list[OrgMemberSchema]:
    repository = OrganizationRepository(session)
    _role_or_404(repository, organization_id, current_user)
    return [
        OrgMemberSchema(user_id=m.user_id, email=m.email, role=m.role)
        for m in repository.members(organization_id)
    ]


@router.post(
    "/{organization_id}/members",
    response_model=OrgMemberSchema,
    status_code=status.HTTP_201_CREATED,
)
def add_member(
    organization_id: str,
    payload: OrgMemberAdd,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> OrgMemberSchema:
    repository = OrganizationRepository(session)
    actor_role = _role_or_404(repository, organization_id, current_user)
    try:
        member = repository.add_member(
            organization_id, payload.email, payload.role, actor_role=actor_role
        )
    except (OrganizationError, OrganizationPermissionError) as error:
        raise _translate(error) from error
    return OrgMemberSchema(user_id=member.user_id, email=member.email, role=member.role)


@router.patch("/{organization_id}/members/{user_id}", response_model=OrgMemberSchema)
def change_member_role(
    organization_id: str,
    user_id: str,
    payload: OrgMemberRoleUpdate,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> OrgMemberSchema:
    repository = OrganizationRepository(session)
    actor_role = _role_or_404(repository, organization_id, current_user)
    try:
        member = repository.change_role(
            organization_id, user_id, payload.role, actor_role=actor_role
        )
    except (OrganizationError, OrganizationPermissionError) as error:
        raise _translate(error) from error
    return OrgMemberSchema(user_id=member.user_id, email=member.email, role=member.role)


@router.delete(
    "/{organization_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
def remove_member(
    organization_id: str,
    user_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    current_user: UserPublic = Depends(get_authenticated_user),  # noqa: B008
) -> Response:
    """Remove a member, or leave the organization by passing your own id."""

    repository = OrganizationRepository(session)
    actor_role = _role_or_404(repository, organization_id, current_user)
    try:
        repository.remove_member(
            organization_id, user_id, actor_id=current_user.id, actor_role=actor_role
        )
    except (OrganizationError, OrganizationPermissionError) as error:
        raise _translate(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
