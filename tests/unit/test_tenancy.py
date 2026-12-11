"""Organizations as the isolation boundary, organization membership management, and the deal
workspace fields (stage, archive, activity).

These tests use real registration and bearer tokens rather than overriding the current user,
so the organization resolution in ``get_current_user`` is exercised end to end.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import update
from sqlalchemy.orm import Session

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.models import OrganizationMemberModel, UserModel
from pe_analyst.deals.api import get_narrator
from pe_analyst.main import app

PASSWORD = "correct-horse-battery"


@dataclass
class Account:
    email: str
    user_id: str
    headers: dict[str, str]
    org_id: str


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_narrator] = lambda: None
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_narrator, None)


def _register(client: TestClient, name: str) -> Account:
    email = f"{name}@example.com"
    registered = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert registered.status_code == 201, registered.text
    token = client.post(
        "/api/v1/auth/token", data={"username": email, "password": PASSWORD}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    organizations = client.get("/api/v1/organizations", headers=headers).json()
    return Account(email, registered.json()["id"], headers, organizations[0]["id"])


def _pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _upload(client: TestClient, account: Account, room_id: str | None = None) -> str:
    response = client.post(
        "/api/v1/documents/upload",
        files={"file": ("cim.pdf", _pdf(), "application/pdf")},
        data={"deal_room_id": room_id} if room_id else None,
        headers=account.headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["document_id"])


def _deal(client: TestClient, account: Account, **fields: Any) -> dict[str, Any]:
    response = client.post(
        "/api/v1/deal-rooms", json={"name": "Project Atlas", **fields}, headers=account.headers
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def _analysis(client: TestClient, account: Account) -> str:
    from tests.unit.test_saved_analyses_and_ownership import _request_body

    response = client.post(
        "/api/v1/deals/analyses", json=_request_body(), headers=account.headers
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


def _join(client: TestClient, owner: Account, member: Account, role: str = "member") -> None:
    response = client.post(
        f"/api/v1/organizations/{owner.org_id}/members",
        json={"email": member.email, "role": role},
        headers=owner.headers,
    )
    assert response.status_code == 201, response.text


# ---------------------------------------------------------------------------
# Registration and organization resolution
# ---------------------------------------------------------------------------


def test_registration_creates_a_personal_organization_owned_by_the_user(
    client: TestClient,
) -> None:
    alice = _register(client, "alice")

    organizations = client.get("/api/v1/organizations", headers=alice.headers).json()

    assert organizations == [{"id": alice.org_id, "name": "alice's workspace", "role": "owner"}]


def test_a_user_with_no_organization_is_refused_tenant_data(
    client: TestClient, app_db: Callable[[], Session]
) -> None:
    alice = _register(client, "alice")
    with app_db() as session:
        session.query(OrganizationMemberModel).delete()
        session.commit()

    assert client.get("/api/v1/deal-rooms", headers=alice.headers).status_code == 403
    # Listing organizations still works, so the user can create one.
    assert client.get("/api/v1/organizations", headers=alice.headers).json() == []


def test_the_organization_header_switches_context_and_is_checked(client: TestClient) -> None:
    alice, bob = _register(client, "alice"), _register(client, "bob")
    _join(client, bob, alice)
    _deal(client, bob)

    # Without the header Alice acts in her own (first) organization, which has no deals.
    assert client.get("/api/v1/deal-rooms", headers=alice.headers).json() == []
    in_bobs_org = {**alice.headers, "X-Organization-Id": bob.org_id}
    # Bob owns the deal and Alice is a plain member, so she sees it only once added to it.
    assert client.get("/api/v1/deal-rooms", headers=in_bobs_org).json() == []

    carol = _register(client, "carol")
    not_a_member = {**carol.headers, "X-Organization-Id": bob.org_id}
    assert client.get("/api/v1/deal-rooms", headers=not_a_member).status_code == 403


# ---------------------------------------------------------------------------
# Isolation between organizations
# ---------------------------------------------------------------------------


def test_nothing_crosses_organizations(client: TestClient) -> None:
    alice, mallory = _register(client, "alice"), _register(client, "mallory")
    room = _deal(client, alice)
    document_id = _upload(client, alice, room["id"])
    analysis_id = _analysis(client, alice)

    m = mallory.headers
    assert client.get("/api/v1/deal-rooms", headers=m).json() == []
    assert client.get(f"/api/v1/deal-rooms/{room['id']}", headers=m).status_code == 404
    assert client.get(f"/api/v1/deal-rooms/{room['id']}/activity", headers=m).status_code == 404
    assert client.get("/api/v1/documents", headers=m).json() == []
    assert client.get(f"/api/v1/documents/{document_id}", headers=m).status_code == 404
    assert client.get(f"/api/v1/documents/{document_id}/file", headers=m).status_code == 404
    assert client.get("/api/v1/deals/analyses", headers=m).json() == []
    assert client.get(f"/api/v1/deals/analyses/{analysis_id}", headers=m).status_code == 404
    # Mallory cannot file her own work into Alice's deal either.
    assert (
        client.post(
            "/api/v1/documents/upload",
            files={"file": ("x.pdf", _pdf(), "application/pdf")},
            data={"deal_room_id": room["id"]},
            headers=m,
        ).status_code
        == 404
    )


def test_an_organization_admin_sees_only_their_own_organization(
    client: TestClient, app_db: Callable[[], Session]
) -> None:
    alice, root = _register(client, "alice"), _register(client, "root")
    _deal(client, alice)
    _upload(client, alice)
    # Make root a platform admin too: that role no longer reaches into other organizations.
    with app_db() as session:
        session.execute(update(UserModel).where(UserModel.id == root.user_id).values(role="admin"))
        session.commit()

    assert client.get("/api/v1/deal-rooms", headers=root.headers).json() == []
    assert client.get("/api/v1/documents", headers=root.headers).json() == []


def test_an_organization_admin_sees_every_members_work_in_it(client: TestClient) -> None:
    owner, analyst = _register(client, "owner"), _register(client, "analyst")
    _join(client, owner, analyst)
    as_analyst = {**analyst.headers, "X-Organization-Id": owner.org_id}
    response = client.post("/api/v1/deal-rooms", json={"name": "Quiet"}, headers=as_analyst)
    room_id = response.json()["id"]

    rooms = client.get("/api/v1/deal-rooms", headers=owner.headers).json()

    assert [room["id"] for room in rooms] == [room_id]
    assert rooms[0]["can_manage"] is True


def test_deal_members_must_belong_to_the_deals_organization(client: TestClient) -> None:
    alice, bob = _register(client, "alice"), _register(client, "bob")
    room = _deal(client, alice)
    add = {"email": bob.email}
    members_url = f"/api/v1/deal-rooms/{room['id']}/members"

    refused = client.post(members_url, json=add, headers=alice.headers)
    assert refused.status_code == 400
    assert "not a member of this organization" in refused.json()["detail"]

    _join(client, alice, bob)
    added = client.post(members_url, json=add, headers=alice.headers)
    assert added.status_code == 201
    as_bob = {**bob.headers, "X-Organization-Id": alice.org_id}
    assert client.get(f"/api/v1/deal-rooms/{room['id']}", headers=as_bob).status_code == 200


# ---------------------------------------------------------------------------
# Managing organization members
# ---------------------------------------------------------------------------


def test_only_owners_and_admins_manage_members_and_only_owners_grant_owner(
    client: TestClient,
) -> None:
    owner, admin, member, newcomer = (
        _register(client, name) for name in ("owner", "admin", "member", "newcomer")
    )
    _join(client, owner, admin, role="admin")
    _join(client, owner, member)
    members_url = f"/api/v1/organizations/{owner.org_id}/members"

    by_member = client.post(members_url, json={"email": newcomer.email}, headers=member.headers)
    assert by_member.status_code == 403
    owner_by_admin = client.post(
        members_url, json={"email": newcomer.email, "role": "owner"}, headers=admin.headers
    )
    assert owner_by_admin.status_code == 403
    by_admin = client.post(members_url, json={"email": newcomer.email}, headers=admin.headers)
    assert by_admin.status_code == 201
    bad_role = client.patch(
        f"{members_url}/{newcomer.user_id}", json={"role": "boss"}, headers=owner.headers
    )
    assert bad_role.status_code == 400


def test_the_last_owner_cannot_leave_or_be_demoted(client: TestClient) -> None:
    owner = _register(client, "owner")
    url = f"/api/v1/organizations/{owner.org_id}/members/{owner.user_id}"

    assert client.delete(url, headers=owner.headers).status_code == 400
    assert client.patch(url, json={"role": "member"}, headers=owner.headers).status_code == 400


def test_non_members_cannot_see_an_organizations_members(client: TestClient) -> None:
    owner, stranger = _register(client, "owner"), _register(client, "stranger")

    response = client.get(
        f"/api/v1/organizations/{owner.org_id}/members", headers=stranger.headers
    )

    assert response.status_code == 404


def test_leaving_an_organization_removes_you_from_its_deals(client: TestClient) -> None:
    owner, bob = _register(client, "owner"), _register(client, "bob")
    _join(client, owner, bob)
    room = _deal(client, owner)
    client.post(
        f"/api/v1/deal-rooms/{room['id']}/members", json={"email": bob.email},
        headers=owner.headers,
    )

    left = client.delete(
        f"/api/v1/organizations/{owner.org_id}/members/{bob.user_id}", headers=bob.headers
    )

    assert left.status_code == 204
    detail = client.get(f"/api/v1/deal-rooms/{room['id']}", headers=owner.headers).json()
    assert [member["email"] for member in detail["members"]] == [owner.email]


# ---------------------------------------------------------------------------
# Deal workspace: stage, archive, activity
# ---------------------------------------------------------------------------


def test_deal_fields_status_and_archive(client: TestClient) -> None:
    alice = _register(client, "alice")
    room = _deal(client, alice, company_name="Atlas Holdings", sector="Software")
    url = f"/api/v1/deal-rooms/{room['id']}"

    assert room["status"] == "screening"
    assert room["company_name"] == "Atlas Holdings"
    assert room["organization_id"] == alice.org_id
    bad = client.patch(url, json={"status": "maybe"}, headers=alice.headers)
    assert bad.status_code == 400
    moved = client.patch(url, json={"status": "diligence"}, headers=alice.headers).json()
    assert moved["status"] == "diligence"

    archived = client.post(f"{url}/archive", headers=alice.headers).json()
    assert archived["archived_at"] is not None
    assert client.get("/api/v1/deal-rooms", headers=alice.headers).json() == []
    listed = client.get(
        "/api/v1/deal-rooms", params={"include_archived": True}, headers=alice.headers
    ).json()
    assert [r["id"] for r in listed] == [room["id"]]
    # Archived deals stay readable, and reopening keeps the stage.
    assert client.get(url, headers=alice.headers).status_code == 200
    reopened = client.post(f"{url}/reopen", headers=alice.headers).json()
    assert reopened["archived_at"] is None
    assert reopened["status"] == "diligence"
    by_status = client.get(
        "/api/v1/deal-rooms", params={"status": "screening"}, headers=alice.headers
    ).json()
    assert by_status == []


def test_deal_activity_records_who_did_what(client: TestClient) -> None:
    alice, bob = _register(client, "alice"), _register(client, "bob")
    _join(client, alice, bob)
    room = _deal(client, alice)
    url = f"/api/v1/deal-rooms/{room['id']}"
    client.patch(url, json={"status": "diligence"}, headers=alice.headers)
    client.post(f"{url}/members", json={"email": bob.email}, headers=alice.headers)
    _upload(client, alice, room["id"])
    client.post(f"{url}/archive", headers=alice.headers)

    events = client.get(f"{url}/activity", headers=alice.headers).json()

    assert [event["verb"] for event in reversed(events)] == [
        "deal.created",
        "deal.status_changed",
        "deal.member_added",
        "document.uploaded",
        "document.processed",
        "deal.archived",
    ]
    # Processing is done by the system (the job), not by Alice.
    assert {event["actor_id"] for event in events} == {alice.user_id, None}
    assert events[1]["actor_id"] is None
    assert events[4]["details"] == {"status": {"from": "screening", "to": "diligence"}}
