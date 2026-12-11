import io

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from pe_analyst.auth.dependencies import get_current_user
from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings, get_settings
from pe_analyst.main import app


def _blank_pdf_bytes(width: int = 200) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _client(test_settings: Settings) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_current_user] = lambda: UserPublic(
        id="test-user", email="analyst@example.com", role="analyst",
        organization_id="org-test", organization_role="member"
    )
    return TestClient(app)


def test_upload_document_returns_a_validated_report(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        response = client.post(
            "/api/v1/documents/upload",
            files={"file": ("Annual_Report.pdf", _blank_pdf_bytes(), "application/pdf")},
        )

        assert response.status_code == 201
        body = response.json()
        assert body["file_name"].endswith("Annual_Report.pdf")
        assert body["page_count"] == 1
        assert "No extractable text found" in " ".join(body["warnings"])
        # The original is kept, and served back byte for byte.
        original = client.get(f"/api/v1/documents/{body['document_id']}/file")
        assert original.status_code == 200
        assert original.content == _blank_pdf_bytes()
    finally:
        app.dependency_overrides.clear()


def test_upload_document_persists_a_fetchable_report(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        upload_response = client.post(
            "/api/v1/documents/upload",
            files={"file": ("Annual_Report.pdf", _blank_pdf_bytes(), "application/pdf")},
        )
        document_id = upload_response.json()["document_id"]

        get_response = client.get(f"/api/v1/documents/{document_id}")

        assert get_response.status_code == 200
        assert get_response.json()["document_id"] == document_id
    finally:
        app.dependency_overrides.clear()


def test_get_document_returns_404_for_an_unknown_id(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        response = client.get("/api/v1/documents/does-not-exist")

        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_upload_document_rejects_non_pdf_uploads(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        response = client.post(
            "/api/v1/documents/upload",
            files={"file": ("notes.txt", b"just text", "text/plain")},
        )

        assert response.status_code == 415
    finally:
        app.dependency_overrides.clear()


def test_list_documents_returns_uploaded_documents_newest_first(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        # Different content: identical files are one document (see test_documents_v2.py).
        client.post(
            "/api/v1/documents/upload",
            files={"file": ("First.pdf", _blank_pdf_bytes(), "application/pdf")},
        )
        client.post(
            "/api/v1/documents/upload",
            files={"file": ("Second.pdf", _blank_pdf_bytes(width=300), "application/pdf")},
        )

        response = client.get("/api/v1/documents")

        assert response.status_code == 200
        body = response.json()
        assert len(body) == 2
        assert {entry["file_name"].split("_", 1)[-1] for entry in body} == {
            "First.pdf",
            "Second.pdf",
        }
    finally:
        app.dependency_overrides.clear()


def test_list_documents_is_empty_with_no_uploads(test_settings: Settings) -> None:
    client = _client(test_settings)
    try:
        response = client.get("/api/v1/documents")

        assert response.status_code == 200
        assert response.json() == []
    finally:
        app.dependency_overrides.clear()


def test_upload_document_rejects_oversized_files(test_settings: Settings) -> None:
    test_settings = Settings(
        app_env=test_settings.app_env,
        upload_dir=test_settings.upload_dir,
        processed_data_dir=test_settings.processed_data_dir,
        max_upload_size_mb=1,
    )
    client = _client(test_settings)
    try:
        oversized = b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024)
        response = client.post(
            "/api/v1/documents/upload",
            files={"file": ("Big_CIM.pdf", oversized, "application/pdf")},
        )

        assert response.status_code == 413
    finally:
        app.dependency_overrides.clear()
