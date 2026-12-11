"""Phase 1 document handling: background processing and status, duplicate detection,
versions, content-based format checks, classification, and object storage."""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import update
from sqlalchemy.orm import Session

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.models import ActivityEventModel, JobModel
from pe_analyst.deals.api import get_narrator
from pe_analyst.document_intelligence.classification import classify
from pe_analyst.jobs.worker import work
from pe_analyst.main import app
from pe_analyst.storage import (
    LocalStorage,
    ObjectNotFoundError,
    S3Storage,
    StorageError,
    validate_key,
)

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
PASSWORD = "correct-horse-battery"
Factory = Callable[[], Session]


@dataclass
class Account:
    email: str
    user_id: str
    headers: dict[str, str]
    org_id: str


def _pdf(width: int = 200) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _client_for(settings: Settings) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_narrator] = lambda: None
    return TestClient(app)


@pytest.fixture
def worker_settings(test_settings: Settings) -> Settings:
    return test_settings.model_copy(update={"job_runner": "worker"})


@pytest.fixture
def client(worker_settings: Settings) -> Iterator[TestClient]:
    """Worker mode: uploads stay queued until the test runs the worker."""

    try:
        yield _client_for(worker_settings)
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_narrator, None)


def _register(client: TestClient, name: str) -> Account:
    email = f"{name}@example.com"
    registered = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    token = client.post(
        "/api/v1/auth/token", data={"username": email, "password": PASSWORD}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    org_id = client.get("/api/v1/organizations", headers=headers).json()[0]["id"]
    return Account(email, registered.json()["id"], headers, org_id)


def _post(
    client: TestClient, account: Account, name: str, data: bytes, **form: str
) -> Any:
    return client.post(
        "/api/v1/documents",
        files={"file": (name, data, "application/pdf")},
        data=form or None,
        headers=account.headers,
    )


def _status(client: TestClient, account: Account, document_id: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/documents/{document_id}/status", headers=account.headers)
    assert response.status_code == 200, response.text
    return dict(response.json())


# ---------------------------------------------------------------------------
# Background processing and status
# ---------------------------------------------------------------------------


def test_an_upload_is_queued_then_processed_and_classified(
    client: TestClient, app_db: Factory, worker_settings: Settings
) -> None:
    alice = _register(client, "alice")
    sample = (SAMPLES / "Meridian_Software_2025.pdf").read_bytes()

    accepted = _post(client, alice, "Meridian_Software_2025.pdf", sample)

    assert accepted.status_code == 202
    queued = accepted.json()
    assert (queued["status"], queued["version"], queued["duplicate"]) == ("queued", 1, False)
    assert queued["size_bytes"] == len(sample)
    document_id = queued["document_id"]
    # The report is not there yet, and the API says why.
    early = client.get(f"/api/v1/documents/{document_id}", headers=alice.headers)
    assert early.status_code == 409
    listed = client.get("/api/v1/documents", headers=alice.headers).json()
    assert [(d["document_id"], d["status"]) for d in listed] == [(document_id, "queued")]

    assert work(app_db, worker_settings, max_jobs=5) == 1

    done = _status(client, alice, document_id)
    assert done["status"] == "processed"
    assert done["page_count"] > 0
    assert done["document_type"] == "annual_report"
    assert done["classification_method"] == "rules"
    assert done["classification"]["signals"][0]["where"] == "page 1"
    report = client.get(f"/api/v1/documents/{document_id}", headers=alice.headers)
    assert report.status_code == 200
    assert report.json()["statement_line_items"]


def test_inline_mode_processes_right_after_the_request(
    test_settings: Settings,
) -> None:
    client = _client_for(test_settings)  # job_runner == "inline"
    try:
        alice = _register(client, "alice")
        document_id = _post(client, alice, "a.pdf", _pdf()).json()["document_id"]

        assert _status(client, alice, document_id)["status"] == "processed"
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_narrator, None)


def test_a_corrupt_file_fails_with_a_reason_and_is_not_retried(
    client: TestClient, app_db: Factory, worker_settings: Settings
) -> None:
    alice = _register(client, "alice")
    document_id = _post(client, alice, "broken.pdf", b"%PDF-1.4\nnot really a pdf").json()[
        "document_id"
    ]

    work(app_db, worker_settings, max_jobs=5)

    failed = _status(client, alice, document_id)
    assert failed["status"] == "failed"
    assert failed["error"]
    with app_db() as session:
        job = session.query(JobModel).one()
        assert (job.status, job.attempts) == ("succeeded", 1)  # recorded, not retried
        verbs = [event.verb for event in session.query(ActivityEventModel)]
        assert "document.processing_failed" in verbs


def test_a_storage_outage_is_retried_then_reported(
    client: TestClient,
    app_db: Factory,
    worker_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = _register(client, "alice")
    document_id = _post(client, alice, "a.pdf", _pdf()).json()["document_id"]

    def unavailable(self: LocalStorage, key: str) -> bytes:
        raise StorageError("bucket unreachable")

    monkeypatch.setattr(LocalStorage, "local_copy", _raising_copy)
    monkeypatch.setattr(LocalStorage, "get", unavailable)
    for _ in range(3):
        work(app_db, worker_settings, max_jobs=1)
        with app_db() as session:
            session.execute(
                update(JobModel).values(run_after=datetime.now(UTC) - timedelta(seconds=1))
            )
            session.commit()

    with app_db() as session:
        job = session.query(JobModel).one()
        assert (job.status, job.attempts) == ("failed", 3)
    failed = _status(client, alice, document_id)
    assert failed["status"] == "failed"
    assert "Upload the document again" in failed["error"]


def _raising_copy(self: LocalStorage, key: str, suffix: str = "") -> Any:
    raise StorageError("bucket unreachable")


# ---------------------------------------------------------------------------
# Duplicates and versions
# ---------------------------------------------------------------------------


def test_the_same_content_is_one_document(client: TestClient, app_db: Factory) -> None:
    alice = _register(client, "alice")
    first = _post(client, alice, "CIM.pdf", _pdf()).json()

    again = _post(client, alice, "CIM copy.pdf", _pdf())

    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["document_id"] == first["document_id"]
    with app_db() as session:
        assert session.query(JobModel).count() == 1  # nothing new queued


def test_a_duplicate_never_reveals_a_colleagues_private_copy(
    client: TestClient,
) -> None:
    owner, colleague = _register(client, "owner"), _register(client, "colleague")
    client.post(
        f"/api/v1/organizations/{owner.org_id}/members",
        json={"email": colleague.email},
        headers=owner.headers,
    )
    private = _post(client, owner, "CIM.pdf", _pdf()).json()["document_id"]
    as_colleague = Account(
        colleague.email,
        colleague.user_id,
        {**colleague.headers, "X-Organization-Id": owner.org_id},
        owner.org_id,
    )

    theirs = _post(client, as_colleague, "CIM.pdf", _pdf())

    assert theirs.status_code == 202
    assert theirs.json()["document_id"] != private


def test_a_new_version_joins_the_family_and_supersedes_in_listings(
    client: TestClient,
) -> None:
    alice, bob = _register(client, "alice"), _register(client, "bob")
    room = client.post("/api/v1/deal-rooms", json={"name": "Atlas"}, headers=alice.headers).json()
    v1 = _post(client, alice, "CIM.pdf", _pdf(), deal_room_id=room["id"]).json()

    v2 = _post(client, alice, "CIM v2.pdf", _pdf(width=300), replaces_document_id=v1["document_id"])

    assert v2.status_code == 202
    body = v2.json()
    assert (body["version"], body["family_id"]) == (2, v1["document_id"])
    assert body["deal_room_id"] == room["id"]  # inherits the deal
    listed = client.get("/api/v1/documents", headers=alice.headers).json()
    assert [d["document_id"] for d in listed] == [body["document_id"]]
    everything = client.get(
        "/api/v1/documents", params={"include_superseded": True}, headers=alice.headers
    ).json()
    assert len(everything) == 2
    versions = client.get(
        f"/api/v1/documents/{v1['document_id']}/versions", headers=alice.headers
    ).json()
    assert [v["version"] for v in versions] == [2, 1]
    # Someone who cannot even read v1 cannot version it.
    refused = _post(client, bob, "x.pdf", _pdf(width=400), replaces_document_id=v1["document_id"])
    assert refused.status_code == 404


# ---------------------------------------------------------------------------
# Format checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("renamed.pdf", b"PK\x03\x04 this is a zip, not a pdf"),
        ("report.txt", b"%PDF-1.4 claims to be a pdf"),
        ("notes.txt", b"just text"),
    ],
)
def test_the_format_is_checked_by_content_and_extension(
    client: TestClient, name: str, data: bytes
) -> None:
    alice = _register(client, "alice")

    response = _post(client, alice, name, data)

    assert response.status_code == 415
    assert ".pdf" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_a_cim_is_classified_as_such_and_its_bridge_noted() -> None:
    pages = [
        (1, "Project Atlas\nConfidential Information Memorandum\nMarch 2026"),
        (2, "Investment highlights: recurring revenue, 40% EBITDA margins"),
        (14, "Adjusted EBITDA reconciliation\nReported EBITDA 5.0\nOwner compensation 0.4"),
    ]

    result = classify(pages, "Atlas_CIM.pdf")

    assert result.document_type == "cim"
    assert result.confidence > 0.9
    assert result.also_contains == ["management_adjustment_schedule"]
    assert {"where": "page 1", "matched": "confidential information memorandum"}.items() <= next(
        s.as_dict() for s in result.signals if s.document_type == "cim"
    ).items()


def test_audited_accounts_and_standalone_bridges_are_recognised() -> None:
    audited = classify(
        [(1, "Atlas Ltd financial statements 2025"),
         (2, "Independent auditor’s report. In our opinion the financial statements "
             "present fairly, in all material respects, the financial position")],
        "statements.pdf",
    )
    bridge = classify([(1, "Adjusted EBITDA Reconciliation FY2023-FY2025")], "schedule.pdf")

    assert audited.document_type == "audited_financials"
    assert bridge.document_type == "management_adjustment_schedule"


def test_without_evidence_a_document_is_other() -> None:
    result = classify([(1, "Minutes of the weekly operations call")], "notes.pdf")

    assert (result.document_type, result.confidence) == ("other", 0.0)


def test_the_analyst_can_correct_the_type_and_processing_keeps_it(
    client: TestClient, app_db: Factory, worker_settings: Settings
) -> None:
    alice = _register(client, "alice")
    document_id = _post(client, alice, "a.pdf", _pdf()).json()["document_id"]
    url = f"/api/v1/documents/{document_id}/classification"

    bad = client.put(url, json={"document_type": "napkin"}, headers=alice.headers)
    assert bad.status_code == 400
    set_by_analyst = client.put(url, json={"document_type": "cim"}, headers=alice.headers)
    assert set_by_analyst.json()["classification_method"] == "analyst"

    work(app_db, worker_settings, max_jobs=5)  # the rules would say "other"

    after = _status(client, alice, document_id)
    assert (after["document_type"], after["classification_method"]) == ("cim", "analyst")
    assert after["classification"]["scores"] == {}  # the rules' view is still kept


# ---------------------------------------------------------------------------
# Serving originals and storage
# ---------------------------------------------------------------------------


def test_originals_are_served_only_through_the_api(
    client: TestClient, app_db: Factory, worker_settings: Settings
) -> None:
    alice, mallory = _register(client, "alice"), _register(client, "mallory")
    document_id = _post(client, alice, "Atlas CIM.pdf", _pdf()).json()["document_id"]

    served = client.get(f"/api/v1/documents/{document_id}/file", headers=alice.headers)

    assert served.status_code == 200
    assert served.content == _pdf()
    assert served.headers["cache-control"] == "private, no-store"
    assert 'filename="Atlas CIM.pdf"' in served.headers["content-disposition"]
    assert (
        client.get(f"/api/v1/documents/{document_id}/file", headers=mallory.headers).status_code
        == 404
    )


@pytest.mark.parametrize("key", ["", "/etc/passwd", "../secrets", "a/../../b", "a\\b"])
def test_storage_keys_cannot_escape_the_root(key: str) -> None:
    with pytest.raises(ValueError):
        validate_key(key)


def test_local_storage_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    storage.put("org/doc/original", b"data", "application/pdf")

    assert storage.get("org/doc/original") == b"data"
    with storage.local_copy("org/doc/original", suffix=".pdf") as path:
        assert path.suffix == ".pdf" and path.read_bytes() == b"data"
    assert not path.exists()  # the temporary copy is cleaned up
    storage.delete("org/doc/original")
    with pytest.raises(ObjectNotFoundError):
        storage.get("org/doc/original")


class _FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.put_kwargs: dict[str, Any] = {}

    def put_object(self, **kwargs: Any) -> None:
        self.put_kwargs = kwargs
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)


def test_s3_storage_encrypts_when_configured_and_maps_missing_keys(
    test_settings: Settings,
) -> None:
    fake = _FakeS3()
    settings = test_settings.model_copy(
        update={"storage_s3_bucket": "deals", "storage_s3_server_side_encryption": "AES256"}
    )
    storage = S3Storage(settings, client=fake)

    storage.put("org/doc/original", b"data", "application/pdf")

    assert fake.put_kwargs["ServerSideEncryption"] == "AES256"
    assert fake.put_kwargs["Bucket"] == "deals"
    assert storage.get("org/doc/original") == b"data"
    with pytest.raises(ObjectNotFoundError):
        storage.get("org/missing/original")
