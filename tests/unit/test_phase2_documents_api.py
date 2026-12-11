"""Phase 2 through the API: spreadsheets and images go through the same upload, processing,
classification and status flow as PDFs, and their extraction is served with exact sources."""

from __future__ import annotations

import io
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.spreadsheet_fixtures import deal_workbook
from tests.unit.test_documents_v2 import Account, _register, _status

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.deals.api import get_narrator
from pe_analyst.document_intelligence import processors
from pe_analyst.main import app

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_settings] = lambda: test_settings  # inline jobs
    app.dependency_overrides[get_narrator] = lambda: None
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_narrator, None)


def _upload(client: TestClient, account: Account, name: str, data: bytes, kind: str) -> Any:
    return client.post(
        "/api/v1/documents", files={"file": (name, data, kind)}, headers=account.headers
    )


def test_a_workbook_is_processed_classified_and_its_cells_served(client: TestClient) -> None:
    alice = _register(client, "alice")

    accepted = _upload(client, alice, "Financials_2023_2025.xlsx", deal_workbook(), XLSX)

    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["document_id"]
    status = _status(client, alice, document_id)
    assert status["status"] == "processed"
    assert status["document_type"] == "historical_financials"
    assert status["mime_type"] == XLSX
    assert status["page_count"] == 3  # sheets

    extraction = client.get(f"/api/v1/documents/{document_id}/extraction", headers=alice.headers)
    assert extraction.status_code == 200
    body = extraction.json()
    assert body["format"] == "xlsx"
    assert [sheet["name"] for sheet in body["sheets"]] == ["P&L", "Monthly", "Old workings"]
    pl = next(t for t in body["tables"] if t["locator"]["sheet"] == "P&L")
    gross = next(c for c in pl["cells"] if c["locator"]["range"] == "C6")
    assert gross["formula"] == "=C4+C5" and gross["cached_value"] == 11500
    assert any("differs from the sum" in w for w in body["warnings"])

    # The page-shaped report says plainly that spreadsheet figures live in the extraction.
    report = client.get(f"/api/v1/documents/{document_id}", headers=alice.headers).json()
    assert report["statement_line_items"] == []
    assert any("cell by cell" in w for w in report["warnings"])


def test_a_csv_is_processed(client: TestClient) -> None:
    alice = _register(client, "alice")
    data = b"Customer,FY2024 revenue,Share\nCustomer A,9000,36%\nCustomer B,6500,26%\n"

    document_id = _upload(client, alice, "top_customers.csv", data, "text/csv").json()[
        "document_id"
    ]

    status = _status(client, alice, document_id)
    assert (status["status"], status["mime_type"]) == ("processed", "text/csv")
    assert status["document_type"] == "customer_data"
    body = client.get(
        f"/api/v1/documents/{document_id}/extraction", headers=alice.headers
    ).json()
    assert body["tables"][0]["locator"] == {
        "kind": "sheet_range", "sheet": "top_customers", "range": "A1:C3"
    }


def test_an_image_fails_clearly_when_the_server_has_no_ocr(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    monkeypatch.setattr(processors, "tesseract_available", lambda: False)
    alice = _register(client, "alice")
    buffer = io.BytesIO()
    Image.new("L", (40, 40), 255).save(buffer, format="PNG")

    document_id = _upload(client, alice, "scan.png", buffer.getvalue(), "image/png").json()[
        "document_id"
    ]

    status = _status(client, alice, document_id)
    assert status["status"] == "failed"
    assert "not installed" in status["error"]
    assert status["mime_type"] == "image/png"


def test_the_extraction_waits_for_processing(test_settings: Settings) -> None:
    worker = test_settings.model_copy(update={"job_runner": "worker"})
    app.dependency_overrides[get_settings] = lambda: worker
    try:
        client = TestClient(app)
        alice = _register(client, "alice")
        document_id = _upload(
            client, alice, "Financials.xlsx", deal_workbook(), XLSX
        ).json()["document_id"]

        early = client.get(f"/api/v1/documents/{document_id}/extraction", headers=alice.headers)

        assert early.status_code == 409
    finally:
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("data.xlsx", b"%PDF-1.4 actually a pdf"),
        ("photo.png", b"PK\x03\x04 a zip named png"),
        ("model.xls", b"PK\x03\x04 an xlsx named xls"),
    ],
)
def test_a_renamed_file_is_refused(client: TestClient, name: str, data: bytes) -> None:
    alice = _register(client, "alice")

    response = _upload(client, alice, name, data, "application/octet-stream")

    assert response.status_code == 415
