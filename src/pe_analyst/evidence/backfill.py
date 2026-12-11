"""Build facts for documents processed before the evidence layer existed, then reconcile
their deals.

    python -m pe_analyst.evidence.backfill

Safe to run more than once: documents that already have facts are skipped. Documents
processed before Phase 2 have no stored extraction; they are listed and need uploading again.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.core.config import Settings, get_settings
from pe_analyst.core.logging import configure_logging, get_logger
from pe_analyst.db.models import DocumentModel
from pe_analyst.db.session import get_engine
from pe_analyst.document_intelligence.extraction import ExtractionStore

from .builder import build_facts
from .reconciliation import reconcile_deals
from .repository import FactRepository

logger = get_logger(__name__)


def backfill(session: Session, settings: Settings) -> dict[str, int]:
    counts = {"documents": 0, "facts": 0, "skipped": 0, "no_extraction": 0}
    deals: set[str | None] = set()
    repository = FactRepository(session)
    documents = session.execute(
        select(DocumentModel).where(DocumentModel.status == "processed")
    ).scalars()
    for document in documents:
        if repository.has_facts(document.id):
            counts["skipped"] += 1
            continue
        extraction = ExtractionStore.load(document.id, settings)
        if extraction is None:
            counts["no_extraction"] += 1
            logger.info(
                "No extraction for %s (%s); upload it again", document.id, document.file_name
            )
            continue
        built = build_facts(extraction, document.document_type)
        counts["facts"] += repository.save(document, built.facts, document.processor_version)
        counts["documents"] += 1
        deals.add(document.deal_room_id)
    session.flush()
    reconcile_deals(session, deals)
    session.commit()
    return counts


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    with Session(get_engine(settings)) as session:
        counts = backfill(session, settings)
    print(
        f"Built {counts['facts']} facts for {counts['documents']} documents; "
        f"{counts['skipped']} already had facts; {counts['no_extraction']} need uploading again."
    )


if __name__ == "__main__":
    main()
