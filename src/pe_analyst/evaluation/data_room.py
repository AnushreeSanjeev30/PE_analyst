"""Data-room evaluation: run a folder of real documents through the whole product and score
the result against an answer key (Phase 10).

    python scripts/evaluate_data_room.py data/test_pack data/test_pack/answer_key.json

The run is the product's own path, not a re-implementation: documents are uploaded through
the API into a private in-memory database, processed by the same jobs, and the facts,
discrepancies, bridge, flags and questions are read back through the API. Nothing is written
to the configured database or storage.

The **answer key** is written by a person who has read the documents (see
``docs/transformation/10-pilot-playbook.md``). Everything in it is optional:

.. code-block:: json

    {
      "name": "Project Kestrel",
      "documents": ["01_CIM.pdf", "02_Accounts.pdf"],
      "replaces": {"12_CIM_v2.pdf": "01_CIM.pdf"},
      "rejected": ["11_not_a_pdf.pdf"],
      "document_types": {"02_Accounts.pdf": "audited_financials"},
      "facts": [{"document": "02_Accounts.pdf", "metric": "revenue", "period": "FY2024",
                 "value": 1000, "scale": "millions"}],
      "facts_complete_for": ["02_Accounts.pdf"],
      "discrepancies": [{"metric": "revenue", "period": "FY2024"}],
      "adjustments": [{"document": "03_Bridge.pdf", "period": "FY2024",
                       "label": "Owner compensation normalisation", "amount": 18}],
      "flags": {"expected": ["adjustments_share"], "not_expected": ["leverage"]}
    }

Scores: classification accuracy; fact recall (and precision for documents listed in
``facts_complete_for``, where every figure was keyed); discrepancy and adjustment precision
and recall; flags expected and flags that should not fire. Each miss and each extra is listed,
so a failed score can be traced to a document and a figure.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

RELATIVE_TOLERANCE = 0.005


class FactKey(BaseModel):
    document: str
    metric: str
    period: str
    # As written in the document (its own scale and sign).
    value: float
    scale: str | None = None


class DiscrepancyKey(BaseModel):
    metric: str
    period: str


class AdjustmentKey(BaseModel):
    document: str
    period: str
    label: str
    amount: float


class FlagKey(BaseModel):
    expected: list[str] = Field(default_factory=list)
    not_expected: list[str] = Field(default_factory=list)


class AnswerKey(BaseModel):
    name: str = "Data room"
    documents: list[str] = Field(default_factory=list)
    replaces: dict[str, str] = Field(default_factory=dict)
    rejected: list[str] = Field(default_factory=list)
    document_types: dict[str, str] = Field(default_factory=dict)
    facts: list[FactKey] = Field(default_factory=list)
    facts_complete_for: list[str] = Field(default_factory=list)
    discrepancies: list[DiscrepancyKey] = Field(default_factory=list)
    adjustments: list[AdjustmentKey] = Field(default_factory=list)
    flags: FlagKey = Field(default_factory=FlagKey)

    @classmethod
    def load(cls, path: Path) -> AnswerKey:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


@dataclass(slots=True)
class Score:
    expected: int = 0
    found: int = 0
    extra: int = 0
    misses: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float | None:
        return round(self.found / self.expected, 4) if self.expected else None

    @property
    def precision(self) -> float | None:
        total = self.found + self.extra
        return round(self.found / total, 4) if total else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "expected": self.expected,
            "found": self.found,
            "extra": self.extra,
            "recall": self.recall,
            "precision": self.precision,
            "misses": self.misses,
            "extras": self.extras,
        }


@dataclass(slots=True)
class DataRoomReport:
    name: str
    documents: dict[str, dict[str, Any]]
    scores: dict[str, Score]
    counts: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "documents": self.documents,
            "scores": {name: score.as_dict() for name, score in self.scores.items()},
            "counts": self.counts,
        }

    def markdown(self) -> str:
        lines = [f"# Data-room evaluation: {self.name}", "", "| Check | Recall | Precision | "
                 "Expected | Found | Extra |", "|---|---|---|---|---|---|"]
        for name, score in self.scores.items():
            recall = "n/a" if score.recall is None else f"{score.recall:.0%}"
            precision = "n/a" if score.precision is None else f"{score.precision:.0%}"
            lines.append(
                f"| {name} | {recall} | {precision} | {score.expected} | {score.found} | "
                f"{score.extra} |"
            )
        lines += ["", "## Counts", ""]
        lines += [f"- {name}: {value}" for name, value in self.counts.items()]
        for name, score in self.scores.items():
            if score.misses or score.extras:
                lines += ["", f"## {name}", ""]
                lines += [f"- missed: {miss}" for miss in score.misses]
                lines += [f"- extra: {extra}" for extra in score.extras]
        lines += ["", "## Documents", "", "| File | Status | Type | Error |", "|---|---|---|---|"]
        for name, info in self.documents.items():
            lines.append(
                f"| {name} | {info.get('status')} | {info.get('document_type') or ''} | "
                f"{(info.get('error') or '').replace('|', '/')[:80]} |"
            )
        return "\n".join(lines) + "\n"


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(RELATIVE_TOLERANCE * max(abs(a), abs(b)), 1e-9)


# ---------------------------------------------------------------------------
# Running the product on a private database
# ---------------------------------------------------------------------------


@contextmanager
def _isolated_app(workdir: Path) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from pe_analyst.core.config import Settings, get_settings
    from pe_analyst.core.enums import Environment
    from pe_analyst.db.base import Base
    from pe_analyst.db.session import get_db_session, get_session_factory
    from pe_analyst.deals.api import get_narrator
    from pe_analyst.main import app

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[t for name, t in Base.metadata.tables.items() if name != "vector_chunks"],
    )
    settings = Settings(
        app_env=Environment.TESTING,
        upload_dir=workdir / "uploads",
        processed_data_dir=workdir / "processed",
        openai_api_key=None,
        groq_api_key=None,
        xai_api_key=None,
        anthropic_api_key=None,
        gemini_api_key=None,
        llm_log_dir=None,
        market_data_provider="unconfigured",
        market_data_cache_dir=workdir / "market_cache",
        storage_backend="local",
        job_runner="inline",
    )

    def factory() -> Session:
        return Session(engine)

    def session_dependency() -> Generator[Session, None, None]:
        with factory() as session:
            yield session

    overrides: dict[Callable[..., Any], Callable[..., Any]] = {
        get_db_session: session_dependency,
        get_session_factory: lambda: factory,
        get_settings: lambda: settings,
        get_narrator: lambda: None,
    }
    saved = {k: app.dependency_overrides.get(k) for k in overrides}
    app.dependency_overrides.update(overrides)
    try:
        yield TestClient(app)
    finally:
        for key, previous in saved.items():
            if previous is None:
                app.dependency_overrides.pop(key, None)
            else:
                app.dependency_overrides[key] = previous
        engine.dispose()


def _upload_all(client: Any, folder: Path, key: AnswerKey) -> tuple[Any, str, dict[str, Any]]:
    password = "evaluation-password-1"
    email = "evaluator@example.com"
    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    token = client.post(
        "/api/v1/auth/token", data={"username": email, "password": password}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    deal = client.post(
        "/api/v1/deal-rooms", json={"name": key.name}, headers=headers
    ).json()["id"]
    names = key.documents or sorted(
        p.name for p in folder.iterdir() if p.is_file() and not p.name.endswith((".md", ".json"))
    )
    documents: dict[str, dict[str, Any]] = {}
    ids: dict[str, str] = {}
    for name in names:
        form: dict[str, str] = {"deal_room_id": deal}
        replaced = key.replaces.get(name)
        if replaced and replaced in ids:
            form = {"replaces_document_id": ids[replaced]}
        response = client.post(
            "/api/v1/documents",
            files={"file": (name, (folder / name).read_bytes(), "application/octet-stream")},
            data=form,
            headers=headers,
        )
        if response.status_code >= 400:
            documents[name] = {"status": "rejected", "error": response.json().get("detail")}
            continue
        body = response.json()
        status = client.get(
            f"/api/v1/documents/{body['document_id']}/status", headers=headers
        ).json()
        ids[name] = body["document_id"]
        documents[name] = {
            "status": "duplicate" if body.get("duplicate") else status["status"],
            "document_type": status.get("document_type"),
            "error": status.get("error"),
        }
    return headers, deal, documents


def run(folder: Path, key: AnswerKey, workdir: Path | None = None) -> DataRoomReport:
    with tempfile.TemporaryDirectory() as temporary:
        root = workdir or Path(temporary)
        with _isolated_app(root) as client:
            headers, deal, documents = _upload_all(client, folder, key)

            def get(path: str) -> Any:
                response = client.get(f"/api/v1{path}", headers=headers)
                response.raise_for_status()
                return response.json()

            facts = get(f"/deal-rooms/{deal}/facts")
            discrepancies = get(f"/deal-rooms/{deal}/discrepancies")
            bridge = get(f"/deal-rooms/{deal}/ebitda-bridge")
            flags = get(f"/deal-rooms/{deal}/red-flags")
            generated = client.post(
                f"/api/v1/deal-rooms/{deal}/questions/generate", headers=headers
            ).json()
    return score(key, documents, facts, discrepancies, bridge, flags, generated["questions"])


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def score(
    key: AnswerKey,
    documents: dict[str, dict[str, Any]],
    facts: list[dict[str, Any]],
    discrepancies: list[dict[str, Any]],
    bridge: dict[str, Any],
    flags: list[dict[str, Any]],
    questions: list[dict[str, Any]],
) -> DataRoomReport:
    scores: dict[str, Score] = {}

    if key.document_types:
        s = Score(expected=len(key.document_types))
        for name, wanted_type in key.document_types.items():
            actual = documents.get(name, {}).get("document_type")
            if actual == wanted_type:
                s.found += 1
            else:
                s.misses.append(f"{name}: expected {wanted_type}, got {actual}")
        scores["classification"] = s

    if key.rejected:
        s = Score(expected=len(key.rejected))
        for name in key.rejected:
            if documents.get(name, {}).get("status") in ("rejected", "failed"):
                s.found += 1
            else:
                s.misses.append(f"{name} was accepted")
        scores["rejections"] = s

    if key.facts:
        s = Score(expected=len(key.facts))
        reported = [f for f in facts if f["classification"] != "calculated"]
        matched: set[str] = set()
        for expected in key.facts:
            hit = next(
                (
                    f for f in reported
                    if f["id"] not in matched
                    and f["document_name"] == expected.document
                    and f["metric"] == expected.metric
                    and f["period_label"] == expected.period
                    and _close(f["reported_value"], expected.value)
                    and (expected.scale is None or f["scale"] == expected.scale)
                ),
                None,
            )
            if hit is None:
                s.misses.append(
                    f"{expected.document}: {expected.metric} {expected.period} = {expected.value:g}"
                )
            else:
                matched.add(hit["id"])
                s.found += 1
        for fact in reported:
            if fact["document_name"] in key.facts_complete_for and fact["id"] not in matched:
                s.extra += 1
                s.extras.append(
                    f"{fact['document_name']}: {fact['metric']} {fact['period_label']} = "
                    f"{fact['reported_value']:g}"
                )
        scores["facts"] = s

    if key.discrepancies:
        expected_pairs = {(d.metric, d.period) for d in key.discrepancies}
        found_pairs = {(d["metric"], d["period_label"]) for d in discrepancies}
        scores["discrepancies"] = _set_score(expected_pairs, found_pairs)

    if key.adjustments:
        expected_items = {
            (a.document, a.period, a.label.lower(), round(a.amount, 6)) for a in key.adjustments
        }
        found_items = {
            (s_["document_name"], period["period_label"], item["label"].lower(),
             round(s_["reported_amount"], 6))
            for period in bridge["periods"]
            for item in period["items"]
            for s_ in item["sources"]
        }
        scores["adjustments"] = _set_score(expected_items, found_items)

    if key.flags.expected or key.flags.not_expected:
        codes = {f["code"] for f in flags}
        s = Score(expected=len(key.flags.expected))
        for code in key.flags.expected:
            if code in codes:
                s.found += 1
            else:
                s.misses.append(code)
        for code in key.flags.not_expected:
            if code in codes:
                s.extra += 1
                s.extras.append(code)
        scores["flags"] = s

    return DataRoomReport(
        name=key.name,
        documents=documents,
        scores=scores,
        counts={
            "documents_processed": sum(d["status"] == "processed" for d in documents.values()),
            "facts": len(facts),
            "discrepancies": len(discrepancies),
            "adjustments": sum(len(p["items"]) for p in bridge["periods"]),
            "flags": len(flags),
            "questions": len(questions),
        },
    )


def _set_score(expected: set[Any], found: set[Any]) -> Score:
    s = Score(expected=len(expected), found=len(expected & found), extra=len(found - expected))
    s.misses = sorted(" / ".join(map(str, item)) for item in expected - found)
    s.extras = sorted(" / ".join(map(str, item)) for item in found - expected)
    return s


__all__ = ["AnswerKey", "DataRoomReport", "Score", "run", "score"]
