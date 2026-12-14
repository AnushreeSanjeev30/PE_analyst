"""Phases 6-10 on the Project Kestrel test pack: the EBITDA bridge and the analyst's decisions,
red flags, management questions, exports and review metrics, through the real upload and API
flow."""

from __future__ import annotations

import io
import zipfile
from typing import Any

from fastapi.testclient import TestClient
from tests.unit.test_documents_v2 import Account, _register
from tests.unit.test_evidence_layer import (  # noqa: F401 - ``client`` is a fixture
    KESTREL,
    _deal_with_pack,
    _facts,
    _one,
    client,
)

from pe_analyst.db.models import DocumentModel, EbitdaAdjustmentModel, EbitdaBridgeModel
from pe_analyst.document_intelligence.extraction import (
    Cell,
    PdfPageLocator,
    ProcessedDocument,
    Table,
    TextBlock,
)
from pe_analyst.evidence.adjustments import build_bridges, categorize
from pe_analyst.evidence.bridge import StoredBridge, compute

PACK = [*KESTREL, "05_Top_Customers_FY2024.csv"]
M = 1_000_000


def _get(api: TestClient, account: Account, path: str, **params: str) -> Any:
    response = api.get(f"/api/v1{path}", params=params, headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()


def _post(api: TestClient, account: Account, path: str, body: Any = None) -> Any:
    return api.post(f"/api/v1{path}", json=body, headers=account.headers)


def _period(bridge: dict[str, Any], label: str = "FY2024") -> dict[str, Any]:
    return next(p for p in bridge["periods"] if p["period_label"] == label)


def _item(period: dict[str, Any], label: str) -> dict[str, Any]:
    return next(i for i in period["items"] if i["label"] == label)


# ---------------------------------------------------------------------------
# Phase 6: the bridge
# ---------------------------------------------------------------------------


def test_the_bridge_reads_both_management_bridges_and_starts_from_the_accounts(
    client: TestClient,  # noqa: F811
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, PACK)

    fy24 = _period(_get(client, alice, f"/deal-rooms/{deal}/ebitda-bridge"))

    # Base: the audited accounts' EBITDA (operating income + D&A), not management's line.
    assert fy24["base"]["value"] == 220 * M
    assert fy24["base"]["source"]["document_name"] == "02_Halden_Audited_Accounts_FY2024.pdf"
    # The dedicated schedule is primary; both bridges add up as written.
    primary, other = fy24["sources"]
    assert primary["document_name"] == "03_Management_Adjusted_EBITDA_Bridge.pdf"
    assert primary["primary"] and primary["foots"] and other["foots"]
    assert (primary["end_value"], other["end_value"]) == (273 * M, 265 * M)
    assert fy24["management_adjusted"] == 273 * M
    assert fy24["management_adjustments_total"] == 53 * M
    assert round(fy24["adjustments_pct_of_base"], 3) == 0.241

    categories = {i["label"]: i["category"] for i in fy24["items"]}
    assert categories == {
        "Owner compensation normalisation": "owner_compensation",
        "One-off legal costs (customer dispute)": "legal_litigation",
        "Restructuring of the Leeds site": "restructuring",
        "Related-party rent adjustment": "related_party",
        "Strategy consulting (non-recurring)": "non_recurring",
    }
    consulting = _item(fy24, "Strategy consulting (non-recurring)")
    assert consulting["missing_from"] == ["01_Project_Kestrel_CIM.pdf"]
    owner = _item(fy24, "Owner compensation normalisation")
    assert [s["document_name"] for s in owner["sources"]] == [
        "03_Management_Adjusted_EBITDA_Bridge.pdf",
        "01_Project_Kestrel_CIM.pdf",
    ]
    assert owner["sources"][1]["locator"] == {"kind": "pdf_page", "page": 4, "bbox": None}
    # Possible support elsewhere: the audited note states the same legal costs.
    legal = _item(fy24, "One-off legal costs (customer dispute)")
    support = legal["mentions"][0]
    assert support["document_name"] == "02_Halden_Audited_Accounts_FY2024.pdf"
    assert support["amount_match"] and "Legal costs of 12" in support["excerpt"]
    # Nothing is accepted on the analyst's behalf.
    assert {i["state"] for i in fy24["items"]} == {"pending"}
    assert fy24["diligence_adjusted"] == 220 * M and fy24["pending_total"] == 53 * M


def test_decisions_are_recorded_with_notes_and_drive_the_diligence_figure(
    client: TestClient,  # noqa: F811
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    path = f"/deal-rooms/{deal}/ebitda-bridge/decisions"
    fy24 = _period(_get(client, alice, f"/deal-rooms/{deal}/ebitda-bridge"))
    key = {i["label"]: i["key"] for i in fy24["items"]}

    def decide(**body: Any) -> Any:
        return _post(client, alice, path, {"period_label": "FY2024", **body})

    assert decide(item_key=key["Related-party rent adjustment"], action="adjust",
                  amount=2 * M).status_code == 400  # no note
    assert decide(item_key=key["Strategy consulting (non-recurring)"],
                  action="reject").status_code == 400  # no note
    assert decide(item_key="no-such-item", action="accept").status_code == 400
    assert decide(action="add", label="Market-rate CFO hire", amount=-3 * M).status_code == 400

    assert decide(item_key=key["Owner compensation normalisation"], action="accept").status_code \
        == 201
    assert decide(
        item_key=key["Related-party rent adjustment"], action="adjust", amount=2 * M,
        note="Audited note 3: rent paid is 4; independent valuation puts market rent at 6.",
    ).status_code == 201
    assert decide(
        item_key=key["Strategy consulting (non-recurring)"], action="reject",
        note="Not in the CIM bridge; the consultants are retained for 2026.",
    ).status_code == 201
    response = decide(
        action="add", label="Market-rate CFO hire", amount=-3 * M,
        note="The founder also acts as CFO; a hire costs about 3.",
    )
    assert response.status_code == 201
    fy24 = _period(response.json())

    states = {i["label"]: (i["state"], i["diligence_amount"]) for i in fy24["items"]}
    assert states["Owner compensation normalisation"] == ("accepted", 18 * M)
    assert states["Related-party rent adjustment"] == ("adjusted", 2 * M)
    assert states["Strategy consulting (non-recurring)"] == ("rejected", 0.0)
    assert states["Market-rate CFO hire"] == ("added", -3 * M)
    assert fy24["diligence_adjusted"] == (220 + 18 + 2 + 0 - 3) * M
    assert fy24["pending_count"] == 2 and fy24["pending_total"] == (12 + 9) * M
    added = _item(fy24, "Market-rate CFO hire")
    assert added["origin"] == "analyst" and added["category"] == "other"

    # Recategorizing keeps the decision; a later decision supersedes, history keeps both.
    owner_key = key["Owner compensation normalisation"]
    decide(item_key=owner_key, action="recategorize", category="related_party")
    decide(item_key=owner_key, action="reject", note="Founder stays on at the same salary.")
    owner = _item(_period(_get(client, alice, f"/deal-rooms/{deal}/ebitda-bridge")),
                  "Owner compensation normalisation")
    assert (owner["state"], owner["category"], owner["category_source"]) == (
        "rejected", "related_party", "analyst",
    )
    assert [h["action"] for h in owner["history"]] == ["accept", "recategorize", "reject"]

    # Removing the analyst's own adjustment.
    decide(item_key=added["key"], action="reject", note="Duplicated in the owner item.")
    fy24 = _period(_get(client, alice, f"/deal-rooms/{deal}/ebitda-bridge"))
    assert "Market-rate CFO hire" not in {i["label"] for i in fy24["items"]}


def _bridge_document(rows: list[list[str]]) -> ProcessedDocument:
    locator = PdfPageLocator(page=1)
    cells = [
        Cell(row=r, column=c, text=text, number=float(text) if c else None, locator=locator)
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    return ProcessedDocument(
        document_id="d1",
        file_name="bridge.pdf",
        format="pdf",
        processor="pdf",
        processor_version="test",
        text_blocks=[
            TextBlock(
                text="Adjusted EBITDA FY2024 ($ in millions)", locator=locator,
                method="pdf_text", confidence=1.0,
            )
        ],
        tables=[
            Table(id="t1", locator=locator, method="pdf_table", n_rows=len(rows), n_columns=2,
                  cells=cells)
        ],
    )


def test_a_bridge_that_does_not_add_up_is_reported() -> None:
    document = _bridge_document([
        ["Reported EBITDA", "100"],
        ["Run-rate savings from the new plant", "10"],
        ["Transaction costs", "5"],
        ["Adjusted EBITDA", "120"],
    ])
    [draft] = build_bridges(document)
    assert [(a.label, a.value, a.category) for a in draft.adjustments] == [
        ("Run-rate savings from the new plant", 10 * M, "synergies"),
        ("Transaction costs", 5 * M, "transaction_costs"),
    ]
    stored = StoredBridge(
        EbitdaBridgeModel(
            id=draft.id, organization_id="o", document_id="d1", period_label="FY2024",
            start_label=draft.start_label, start_value=draft.start_value,
            end_label=draft.end_label, end_value=draft.end_value, scale="millions",
            locator=draft.locator, method="pdf_table", confidence=1.0,
        ),
        DocumentModel(id="d1", file_name="bridge.pdf", document_type="cim"),
        [
            EbitdaAdjustmentModel(
                id=a.id, bridge_id=draft.id, document_id="d1", position=a.position,
                label=a.label, item_key=a.item_key, reported_amount=a.reported_amount,
                raw_text=a.raw_text, scale=a.scale, value=a.value, period_label="FY2024",
                category=a.category, locator=a.locator, method="pdf_table", confidence=1.0,
            )
            for a in draft.adjustments
        ],
    )
    [period] = compute([], [stored], [], []).periods
    [source] = period.sources
    assert not source.foots and source.footing_difference == -5
    assert period.base is not None and "management's starting figure" in period.base.reason
    assert any("does not add up" in note for note in period.notes)


def test_tables_without_both_bridge_ends_are_not_bridges() -> None:
    assert build_bridges(_bridge_document([["Reported EBITDA", "100"], ["Other", "5"]])) == []
    assert build_bridges(_bridge_document([["Revenue", "100"], ["Adjusted EBITDA", "5"]])) == []
    assert categorize("Acquisition costs") == "transaction_costs"
    assert categorize("Pro forma EBITDA of the acquired business") == "pro_forma"


# ---------------------------------------------------------------------------
# Phase 7: red flags
# ---------------------------------------------------------------------------


def test_red_flags_fire_by_rule_with_evidence(client: TestClient) -> None:  # noqa: F811
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, PACK)

    flags = _get(client, alice, f"/deal-rooms/{deal}/red-flags")
    codes = {f["code"] for f in flags}
    assert {
        "adjustments_share", "material_discrepancy", "cash_conversion", "related_party",
        "adjustment_inconsistent", "customer_concentration", "capex_below_depreciation",
        "spreadsheet_totals", "hidden_content",
    } <= codes
    # Nothing fires that the data does not support.
    assert not codes & {"revenue_decline", "margin_decline", "leverage", "audit_opinion",
                        "bridge_does_not_foot", "projection_step_up"}
    severities = [f["severity"] for f in flags]
    assert severities == sorted(severities, key=["high", "medium", "low"].index)

    share = _one(flags, code="adjustments_share")
    assert share["severity"] == "high" and round(share["metrics"]["share"], 3) == 0.241
    cash = _one(flags, code="cash_conversion", period_label="FY2024")
    assert round(cash["metrics"]["conversion"], 3) == round(140 / 220, 3)
    assert {e["document_name"] for e in cash["evidence"]} == {
        "02_Halden_Audited_Accounts_FY2024.pdf"
    }
    customer = _one(flags, code="customer_concentration")
    assert customer["severity"] == "high" and customer["metrics"]["largest_share"] == 0.23
    assert customer["evidence"][0]["locator"]["kind"] == "sheet_range"
    revenue = next(
        f for f in flags if f["code"] == "material_discrepancy" and f["title"].startswith("Revenue")
    )
    assert revenue["severity"] == "high" and "rule" in revenue


def test_flag_reviews_need_a_reason_to_dismiss_and_follow_the_data(
    client: TestClient,  # noqa: F811
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    flags = _get(client, alice, f"/deal-rooms/{deal}/red-flags")
    cash = _one(flags, code="cash_conversion", period_label="FY2024")
    path = f"/deal-rooms/{deal}/red-flags/{cash['signature']}/review"

    assert _post(client, alice, path, {"status": "dismissed"}).status_code == 400
    assert _post(client, alice, path, {"status": "wrong"}).status_code == 400
    response = _post(client, alice, path, {"status": "dismissed", "note": "Seasonal; Q1 inflow."})
    assert response.status_code == 200 and response.json()["status"] == "dismissed"
    flags = _get(client, alice, f"/deal-rooms/{deal}/red-flags")
    assert flags[-1]["signature"] == cash["signature"]  # dismissed flags sort last
    assert flags[-1]["review_note"] == "Seasonal; Q1 inflow."

    # Rejecting the CIM's revenue figure removes the revenue disagreement and its flag.
    revenue = _one(_facts(client, alice, deal), metric="revenue", period_label="FY2024",
                   document_name="01_Project_Kestrel_CIM.pdf")
    _post(client, alice, f"/facts/{revenue['id']}/reviews",
          {"action": "reject", "reason": "Includes a 2025 contract."})
    titles = [f["title"] for f in _get(client, alice, f"/deal-rooms/{deal}/red-flags")]
    assert not any(t.startswith("Revenue FY2024") for t in titles)
    missing = _post(client, alice, f"/deal-rooms/{deal}/red-flags/{'0' * 64}/review",
                    {"status": "confirmed"})
    assert missing.status_code == 404


# ---------------------------------------------------------------------------
# Phase 8: questions
# ---------------------------------------------------------------------------


def test_questions_cite_their_evidence_and_are_generated_once(
    client: TestClient,  # noqa: F811
) -> None:
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, PACK)
    generate = f"/deal-rooms/{deal}/questions/generate"

    first = _post(client, alice, generate).json()
    assert first["created"] > 10
    assert _post(client, alice, generate).json()["created"] == 0

    questions = first["questions"]
    consulting = next(q for q in questions if "Strategy consulting" in q["text"])
    assert consulting["priority"] == "high" and consulting["topic"] == "adjustments"
    assert "$8m" in consulting["text"] and "not included in 01_Project_Kestrel_CIM.pdf" in \
        consulting["text"]
    assert consulting["evidence"][0]["locator"] == {"kind": "pdf_page", "page": 1, "bbox": None}
    revenue = next(q for q in questions if q["text"].startswith("Revenue for FY2024"))
    assert "$1,000m in 02_Halden_Audited_Accounts_FY2024.pdf, p.3" in revenue["text"]
    assert "$1,050m in 01_Project_Kestrel_CIM.pdf, p.3" in revenue["text"]
    # Flags already asked through a discrepancy or adjustment question are not asked twice.
    assert not any(q["source_ref"].get("code") == "material_discrepancy" for q in questions)
    assert all(q["status"] == "draft" and not q["stale"] for q in questions)

    # Edits survive regeneration; answering needs an answer.
    path = f"/questions/{revenue['id']}"
    edited = client.patch(f"/api/v1{path}", json={"text": "Why does the CIM show 1,050?"},
                          headers=alice.headers).json()
    assert edited["edited"] and edited["generated_text"] == revenue["text"]
    assert client.patch(f"/api/v1{path}", json={"status": "answered"},
                        headers=alice.headers).status_code == 400
    answered = client.patch(f"/api/v1{path}", json={"answer": "A January 2025 contract."},
                            headers=alice.headers).json()
    assert answered["status"] == "answered" and answered["answered_at"]
    _post(client, alice, generate)
    kept = next(q for q in _get(client, alice, f"/deal-rooms/{deal}/questions")
                if q["id"] == revenue["id"])
    assert kept["text"] == "Why does the CIM show 1,050?"

    # Resolving the disagreement makes its question stale, never deletes it.
    discrepancy = next(
        d for d in _get(client, alice, f"/deal-rooms/{deal}/discrepancies")
        if d["metric"] == "revenue"
    )
    _post(client, alice, f"/discrepancies/{discrepancy['id']}/resolve",
          {"resolution": "a_correct", "note": "The audited figure stands."})
    kept = next(q for q in _get(client, alice, f"/deal-rooms/{deal}/questions")
                if q["id"] == revenue["id"])
    assert kept["stale"]

    manual = _post(client, alice, f"/deal-rooms/{deal}/questions",
                   {"text": "Who are the key staff?", "topic": "other", "priority": "low"})
    assert manual.status_code == 201 and manual.json()["source_kind"] == "manual"
    assert _post(client, alice, f"/deal-rooms/{deal}/questions",
                 {"text": "x", "topic": "nope"}).status_code == 400


# ---------------------------------------------------------------------------
# Phase 9: exports
# ---------------------------------------------------------------------------


def test_exports_carry_the_evidence(client: TestClient) -> None:  # noqa: F811
    from openpyxl import load_workbook

    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, PACK)
    _post(client, alice, f"/deal-rooms/{deal}/questions/generate")

    response = client.get(f"/api/v1/deal-rooms/{deal}/exports/workbook", headers=alice.headers)
    assert response.status_code == 200
    assert "Project_Kestrel_diligence_workbook.xlsx" in response.headers["content-disposition"]
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == [
        "Summary", "EBITDA bridge", "Facts", "Discrepancies", "Red flags", "Questions", "Sources",
    ]
    bridge = book["EBITDA bridge"]
    formulas = [c.value for row in bridge.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert any(f.startswith("=F") and "SUM(F" in f for f in formulas)  # live diligence total
    assert any("SUMIF" in f for f in formulas)
    facts = book["Facts"]
    assert facts.max_row - 1 == len(_facts(client, alice, deal))
    assert facts["A1"].value == "Metric" and facts.freeze_panes == "A2"

    pdf = client.get(f"/api/v1/deal-rooms/{deal}/exports/screening-report",
                     headers=alice.headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    docx = client.get(f"/api/v1/deal-rooms/{deal}/exports/screening-report",
                      params={"format": "docx"}, headers=alice.headers)
    assert zipfile.is_zipfile(io.BytesIO(docx.content))
    from docx import Document

    text = "\n".join(p.text for p in Document(io.BytesIO(docx.content)).paragraphs)
    assert "Screening report: Project Kestrel" in text and "Main questions for management" in text
    questions = client.get(f"/api/v1/deal-rooms/{deal}/exports/questions", headers=alice.headers)
    body = "\n".join(p.text for p in Document(io.BytesIO(questions.content)).paragraphs)
    assert "Strategy consulting" in body and "References:" in body


# ---------------------------------------------------------------------------
# Phase 10: review metrics, and access
# ---------------------------------------------------------------------------


def test_review_metrics_count_what_the_team_did(client: TestClient) -> None:  # noqa: F811
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice)
    facts = _facts(client, alice, deal)
    _post(client, alice, f"/facts/{facts[0]['id']}/reviews", {"action": "accept"})
    _post(client, alice, f"/facts/{facts[1]['id']}/reviews",
          {"action": "correct", "corrected_value": 1.0, "reason": "Typo"})
    _post(client, alice, f"/deal-rooms/{deal}/questions/generate")

    metrics = _get(client, alice, f"/deal-rooms/{deal}/review-metrics")
    assert metrics["facts"]["total"] == len(facts)
    assert metrics["facts"]["reviewed"] == 2 and metrics["facts"]["error_rate"] == 0.5
    assert metrics["documents"]["processed"] == 4
    assert metrics["bridge"]["items"] == 5 and metrics["bridge"]["by_state"] == {"pending": 5}
    assert metrics["questions"]["generated"] > 0 and metrics["questions"]["edit_rate"] == 0
    assert metrics["timeline"]["hours_to_first_questions"] is not None


def test_diligence_routes_never_cross_organizations(client: TestClient) -> None:  # noqa: F811
    alice = _register(client, "alice")
    mallory = _register(client, "mallory")
    deal = _deal_with_pack(client, alice, KESTREL[:1])
    question = _post(client, alice, f"/deal-rooms/{deal}/questions",
                     {"text": "Private question", "topic": "other", "priority": "low"}).json()

    for path in ("ebitda-bridge", "red-flags", "questions", "review-metrics", "exports/workbook",
                 "exports/screening-report"):
        assert client.get(f"/api/v1/deal-rooms/{deal}/{path}",
                          headers=mallory.headers).status_code == 404
    assert client.patch(f"/api/v1/questions/{question['id']}", json={"text": "mine"},
                        headers=mallory.headers).status_code == 404
    assert _post(client, mallory, f"/deal-rooms/{deal}/ebitda-bridge/decisions",
                 {"period_label": "FY2024", "action": "accept", "item_key": "x"}).status_code \
        == 404


def test_summary_and_overview_dashboards(client: TestClient) -> None:  # noqa: F811
    alice = _register(client, "alice")
    deal = _deal_with_pack(client, alice, PACK)
    _post(client, alice, f"/deal-rooms/{deal}/questions/generate")

    summary = _get(client, alice, f"/deal-rooms/{deal}/summary")
    assert summary["documents"]["processed"] == 5 and summary["scale"] == "millions"
    assert summary["bridge"]["period_label"] == "FY2024"
    assert summary["bridge"]["management_adjusted"] == 273 * M
    assert summary["flags"]["high"] >= 4 and len(summary["top_flags"]) == 5
    revenue = next(r for r in summary["key_figures"] if r["metric"] == "revenue")
    assert revenue["values"]["FY2024"]["value"] == 1000 * M
    assert revenue["values"]["FY2024"]["document_name"] == "02_Halden_Audited_Accounts_FY2024.pdf"
    steps = {s["key"]: s for s in summary["progress"]}
    assert steps["documents"]["done"] == steps["documents"]["total"] == 5
    assert steps["adjustments"] == {"key": "adjustments", "label": "Adjustments decided",
                                    "done": 0, "total": 5, "tab": "bridge"}

    second = client.post("/api/v1/deal-rooms", json={"name": "Empty deal"},
                         headers=alice.headers).json()["id"]
    board = _get(client, alice, "/overview")
    assert board["totals"]["deals"] == 2 and board["by_stage"] == {"screening": 2}
    rows = {r["name"]: r for r in board["deals"]}
    assert rows["Project Kestrel"]["high_flags"] >= 4
    assert rows["Project Kestrel"]["pending_adjustments"] == 5
    assert rows["Empty deal"]["documents"] == 0 and rows["Empty deal"]["progress_ratio"] is None
    assert board["attention"] and all(a["deal_id"] == deal for a in board["attention"])
    assert board["activity"][0]["deal_name"] in {"Project Kestrel", "Empty deal"}
    assert second in rows["Empty deal"]["deal_id"]
    # Another organization sees none of it.
    mallory = _register(client, "mallory")
    assert _get(client, mallory, "/overview")["totals"]["deals"] == 0
