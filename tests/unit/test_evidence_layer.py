"""Phases 3-5 on the Project Kestrel test pack: canonical facts, the review gate, and
cross-document reconciliation, through the real upload and API flow."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.unit.test_documents_v2 import Account, _register

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.db.models import FinancialFactModel
from pe_analyst.deals.api import get_narrator
from pe_analyst.document_intelligence.extraction import (
    Cell,
    PdfPageLocator,
    ProcessedDocument,
    SheetRangeLocator,
    Table,
    TextBlock,
)
from pe_analyst.evidence.backfill import backfill
from pe_analyst.evidence.builder import build_facts
from pe_analyst.evidence.metrics import metric_for
from pe_analyst.main import app

PACK = Path(__file__).resolve().parents[2] / "data" / "test_pack"
KESTREL = [
    "01_Project_Kestrel_CIM.pdf",
    "02_Halden_Audited_Accounts_FY2024.pdf",
    "03_Management_Adjusted_EBITDA_Bridge.pdf",
    "04_Halden_Financials_2022_2025.xlsx",
]


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_settings] = lambda: test_settings  # inline jobs
    app.dependency_overrides[get_narrator] = lambda: None
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_narrator, None)


def _deal_with_pack(client: TestClient, account: Account, files: list[str] = KESTREL) -> str:
    deal = client.post(
        "/api/v1/deal-rooms", json={"name": "Project Kestrel"}, headers=account.headers
    ).json()["id"]
    for name in files:
        response = client.post(
            "/api/v1/documents",
            files={"file": (name, (PACK / name).read_bytes(), "application/octet-stream")},
            data={"deal_room_id": deal},
            headers=account.headers,
        )
        assert response.status_code == 202, response.text
    return str(deal)


def _facts(client: TestClient, account: Account, deal: str, **params: str) -> list[dict[str, Any]]:
    response = client.get(
        f"/api/v1/deal-rooms/{deal}/facts", params=params, headers=account.headers
    )
    assert response.status_code == 200, response.text
    return list(response.json())


def _discrepancies(client: TestClient, account: Account, deal: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/v1/deal-rooms/{deal}/discrepancies", headers=account.headers)
    assert response.status_code == 200, response.text
    return list(response.json())


def _one(items: list[dict[str, Any]], **match: Any) -> dict[str, Any]:
    found = [i for i in items if all(i.get(k) == v for k, v in match.items())]
    assert len(found) == 1, f"{match}: {len(found)} matches"
    return found[0]


# ---------------------------------------------------------------------------
# Phase 3: facts
# ---------------------------------------------------------------------------


def test_facts_carry_period_basis_unit_and_source(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)

    facts = _facts(client, alice, deal)

    audited = _one(
        facts,
        metric="revenue",
        period_label="FY2024",
        document_name="02_Halden_Audited_Accounts_FY2024.pdf",
    )
    assert audited["value"] == 1_000_000_000 and audited["scale"] == "millions"
    assert (audited["basis"], audited["basis_source"]) == ("actual", "document_type")
    assert audited["locator"] == {"kind": "pdf_page", "page": 3, "bbox": None}
    workbook = _one(
        facts,
        metric="revenue",
        period_label="FY2024",
        document_name="04_Halden_Financials_2022_2025.xlsx",
    )
    assert workbook["reported_value"] == 1_000_000 and workbook["scale"] == "thousands"
    assert workbook["value"] == 1_000_000_000  # the same figure, once units are applied
    assert workbook["locator"] == {"kind": "sheet_range", "sheet": "P&L", "range": "D4"}
    budget = _one(
        facts, metric="revenue", period_label="FY2025", document_name=workbook["document_name"]
    )
    assert (budget["basis"], budget["basis_source"]) == ("budget", "header")
    # Costs are magnitudes whatever their printed sign; the printed value stays.
    cogs = _one(
        facts,
        metric="cost_of_goods_sold",
        period_label="FY2024",
        document_name=workbook["document_name"],
    )
    assert (cogs["reported_value"], cogs["value"]) == (-600_000, 600_000_000)


def test_adjusted_ebitda_is_never_ebitda_and_calculated_facts_show_their_inputs(
    client: TestClient,
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    facts = _facts(client, alice, deal)

    adjusted = [f for f in facts if f["metric"] == "adjusted_ebitda"]
    assert sorted(f["value"] for f in adjusted) == [265_000_000, 273_000_000]
    derived = _one(
        facts,
        metric="ebitda",
        period_label="FY2024",
        document_name="02_Halden_Audited_Accounts_FY2024.pdf",
    )
    assert derived["classification"] == "calculated" and derived["formula"] == "EBIT + D&A"
    inputs = {f["id"]: f for f in facts}
    assert {inputs[i]["metric"] for i in derived["derived_from"]} == {
        "ebit",
        "depreciation_amortization",
    }


def test_a_formula_never_calculated_yields_no_fact(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, ["04_Halden_Financials_2022_2025.xlsx"])

    ebitda = [f for f in _facts(client, alice, deal) if f["metric"] == "ebitda"]

    assert sorted(f["period_label"] for f in ebitda) == ["FY2022", "FY2023", "FY2024"]  # no FY2025


def test_labels_match_exactly_and_unknown_units_stay_unknown() -> None:
    assert metric_for("Revenue growth") is None
    assert metric_for("Adjusted EBITDA") == "adjusted_ebitda"
    assert metric_for("Total revenues") == "revenue"
    cell = lambda r, c, t, n=None: Cell(  # noqa: E731
        row=r, column=c, text=t, number=n, locator=SheetRangeLocator(sheet="S", range="A1")
    )
    table = Table(
        id="t1",
        locator=PdfPageLocator(page=1),
        method="pdf_table",
        n_rows=2,
        n_columns=3,
        cells=[
            cell(0, 1, "2024"),
            cell(0, 2, "2023"),
            cell(1, 0, "Revenue"),
            cell(1, 1, "1,000", 1000.0),
            cell(1, 2, "900", 900.0),
        ],
    )
    document = ProcessedDocument(
        document_id="d",
        file_name="x.pdf",
        format="pdf",
        processor="pdf",
        processor_version="1",
        tables=[table],
        text_blocks=[
            TextBlock(
                text="Revenue table",
                locator=PdfPageLocator(page=1),
                method="pdf_text",
                confidence=1,
            )
        ],
    )

    result = build_facts(document, None)

    assert [(f.period_label, f.reported_value, f.scale, f.value) for f in result.facts] == [
        ("FY2024", 1000.0, None, None),
        ("FY2023", 900.0, None, None),
    ]
    assert result.notes and "no unit" in result.notes[0]


# ---------------------------------------------------------------------------
# Phase 5: reconciliation
# ---------------------------------------------------------------------------


def test_the_planted_disagreements_are_found_and_agreements_are_not(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)

    found = {(d["metric"], d["period_label"]): d for d in _discrepancies(client, alice, deal)}

    revenue = found[("revenue", "FY2024")]
    # The most authoritative source is side A; nothing is chosen between them.
    assert revenue["a"]["document_name"] == "02_Halden_Audited_Accounts_FY2024.pdf"
    assert revenue["b"]["document_name"] == "01_Project_Kestrel_CIM.pdf"
    assert (revenue["value_a"], revenue["value_b"]) == (1_000_000_000, 1_050_000_000)
    assert revenue["pct_difference"] == pytest.approx(0.05)
    assert "management_vs_audited" in {r["code"] for r in revenue["reasons"]}
    assert revenue["status"] == "open"
    ebitda = found[("ebitda", "FY2024")]
    assert {ebitda["a"]["value"], ebitda["b"]["value"]} == {220_000_000, 210_000_000}
    assert ("adjusted_ebitda", "FY2024") in found  # CIM 265 vs management schedule 273
    # The workbook's revenue (in thousands) agrees with the audited accounts (in millions).
    assert all(
        "04_Halden" not in d["a"]["document_name"] + d["b"]["document_name"]
        for key, d in found.items()
        if key == ("revenue", "FY2024")
    )
    assert ("revenue", "FY2023") not in found and ("revenue", "FY2025") not in found


def test_a_resolution_needs_a_note_and_survives_recomputation(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    revenue = next(d for d in _discrepancies(client, alice, deal) if d["metric"] == "revenue")
    url = f"/api/v1/discrepancies/{revenue['id']}/resolve"

    assert (
        client.post(
            url, json={"resolution": "a_correct", "note": " "}, headers=alice.headers
        ).status_code
        == 400
    )
    resolved = client.post(
        url,
        json={"resolution": "a_correct", "note": "CIM includes a contract signed in January 2025."},
        headers=alice.headers,
    )
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"

    summary = client.post(f"/api/v1/deal-rooms/{deal}/reconcile", headers=alice.headers).json()
    again = next(d for d in _discrepancies(client, alice, deal) if d["metric"] == "revenue")
    assert again["status"] == "resolved" and again["resolution"] == "a_correct"
    assert summary["resolved"] == 1 and summary["open"] >= 2


# ---------------------------------------------------------------------------
# Phase 4: the review gate
# ---------------------------------------------------------------------------


def test_a_correction_keeps_the_original_and_settles_the_disagreement(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    cim_revenue = _one(
        _facts(client, alice, deal),
        metric="revenue",
        period_label="FY2024",
        document_name="01_Project_Kestrel_CIM.pdf",
    )
    url = f"/api/v1/facts/{cim_revenue['id']}/reviews"

    no_reason = client.post(
        url, json={"action": "correct", "corrected_value": 1000}, headers=alice.headers
    )
    assert no_reason.status_code == 400
    corrected = client.post(
        url,
        json={"action": "correct", "corrected_value": 1000, "reason": "Exclude the 2025 contract."},
        headers=alice.headers,
    ).json()

    assert corrected["status"] == "corrected"
    assert corrected["classification"] == "analyst_confirmed"
    assert (corrected["reported_value"], corrected["current_reported_value"]) == (1050, 1000)
    assert corrected["current_value"] == 1_000_000_000
    assert [h["action"] for h in corrected["history"]] == ["correct"]
    assert corrected["history"][0]["reviewer_email"] == "alice@example.com"
    remaining = {(d["metric"], d["period_label"]) for d in _discrepancies(client, alice, deal)}
    assert ("revenue", "FY2024") not in remaining


def test_rejected_facts_leave_the_comparison(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    workbook_ebitda = _one(
        _facts(client, alice, deal),
        metric="ebitda",
        period_label="FY2024",
        document_name="04_Halden_Financials_2022_2025.xlsx",
    )

    rejected = client.post(
        f"/api/v1/facts/{workbook_ebitda['id']}/reviews",
        json={"action": "reject", "reason": "Workbook EBITDA predates the legal-cost reclass."},
        headers=alice.headers,
    ).json()

    assert rejected["status"] == "rejected" and rejected["current_value"] is None
    assert ("ebitda", "FY2024") not in {
        (d["metric"], d["period_label"]) for d in _discrepancies(client, alice, deal)
    }
    pending = _facts(client, alice, deal, fact_status="rejected")
    assert [f["id"] for f in pending] == [workbook_ebitda["id"]]


def test_reviews_are_append_only_and_need_a_valid_action(client: TestClient) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, ["02_Halden_Audited_Accounts_FY2024.pdf"])
    fact = _facts(client, alice, deal)[0]
    url = f"/api/v1/facts/{fact['id']}/reviews"

    assert client.post(url, json={"action": "approve"}, headers=alice.headers).status_code == 400
    client.post(url, json={"action": "reject", "reason": "misread"}, headers=alice.headers)
    final = client.post(url, json={"action": "accept"}, headers=alice.headers).json()

    assert final["status"] == "accepted"
    assert [h["action"] for h in final["history"]] == ["reject", "accept"]


def test_facts_and_discrepancies_never_cross_organizations(client: TestClient) -> None:
    alice, mallory = _register(client, "alice"), _register(client, "mallory")
    deal = _deal_with_pack(client, alice, KESTREL[:2])
    fact = _facts(client, alice, deal)[0]
    discrepancy = _discrepancies(client, alice, deal)[0]

    m = mallory.headers
    assert client.get(f"/api/v1/deal-rooms/{deal}/facts", headers=m).status_code == 404
    assert client.get(f"/api/v1/deal-rooms/{deal}/discrepancies", headers=m).status_code == 404
    assert client.get(f"/api/v1/facts/{fact['id']}", headers=m).status_code == 404
    review = client.post(
        f"/api/v1/facts/{fact['id']}/reviews", json={"action": "accept"}, headers=m
    )
    assert review.status_code == 404
    resolve = client.post(
        f"/api/v1/discrepancies/{discrepancy['id']}/resolve",
        json={"resolution": "a_correct", "note": "x"},
        headers=m,
    )
    assert resolve.status_code == 404


def test_backfill_builds_facts_for_documents_that_have_none(
    client: TestClient, app_db: Callable[[], Session], test_settings: Settings
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, KESTREL[:2])
    with app_db() as session:
        session.query(FinancialFactModel).delete()
        session.commit()
    assert _facts(client, alice, deal) == []

    with app_db() as session:
        counts = backfill(session, test_settings)

    assert counts["documents"] == 2 and counts["facts"] > 0
    assert _facts(client, alice, deal)
    assert any(d["metric"] == "revenue" for d in _discrepancies(client, alice, deal))
