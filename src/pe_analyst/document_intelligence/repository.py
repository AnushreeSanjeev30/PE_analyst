"""Document ownership and sharing: who may read which document.

The extracted report stays on disk (``DocumentReportStore``); this table decides who may see it.
A document belongs to one organization and is never readable outside it. Inside it, a
document is readable by the user who uploaded it, by everyone on the deal room it is filed in,
and by the organization's owners and admins. A document with no row here is visible to nobody,
so anything written before ownership existed is hidden rather than leaked.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from pe_analyst.activity import ActivityRepository
from pe_analyst.auth.models import UserPublic
from pe_analyst.core.config import Settings
from pe_analyst.db.models import DocumentModel
from pe_analyst.deal_rooms.repository import accessible_room_ids

from .schemas import DocumentIntelligenceReport
from .storage import DocumentReportStore


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        report: DocumentIntelligenceReport,
        owner: UserPublic,
        deal_room_id: str | None = None,
    ) -> None:
        """Register an already-processed report as a document (scripts and tests). Uploads go
        through ``ingestion.accept_upload`` instead."""

        self.session.merge(
            DocumentModel(
                id=report.document_id,
                family_id=report.document_id,
                version=1,
                organization_id=owner.require_organization(),
                owner_id=owner.id,
                file_name=report.file_name,
                page_count=report.page_count,
                deal_room_id=deal_room_id,
                storage_key=report.file_name,
                status="processed",
                processor="pdf",
            )
        )
        ActivityRepository(self.session).record(
            owner,
            "document.uploaded",
            "document",
            report.document_id,
            deal_room_id=deal_room_id,
            details={"file_name": report.file_name},
        )
        self.session.commit()

    def visible(
        self,
        user: UserPublic,
        *,
        deal_room_id: str | None = None,
        latest_only: bool = False,
    ) -> list[DocumentModel]:
        """Documents ``user`` may read, most recently uploaded first.

        ``deal_room_id`` narrows the result to one room (which the caller must already have
        checked the user can access). ``latest_only`` leaves out versions a newer upload has
        superseded.
        """

        statement = (
            select(DocumentModel)
            .where(DocumentModel.organization_id == user.require_organization())
            .order_by(DocumentModel.created_at.desc())
        )
        if latest_only:
            newer = aliased(DocumentModel)
            statement = statement.where(
                ~select(newer.id)
                .where(
                    newer.family_id == DocumentModel.family_id,
                    newer.version > DocumentModel.version,
                )
                .exists()
            )
        if not user.is_org_admin:
            rooms = accessible_room_ids(self.session, user)
            statement = statement.where(
                or_(DocumentModel.owner_id == user.id, DocumentModel.deal_room_id.in_(rooms))
            )
        if deal_room_id is not None:
            statement = statement.where(DocumentModel.deal_room_id == deal_room_id)
        return list(self.session.execute(statement).scalars())

    def visible_ids(self, user: UserPublic) -> list[str]:
        return [document.id for document in self.visible(user)]

    def get(self, document_id: str, user: UserPublic) -> DocumentModel | None:
        """The ownership row, or None when it doesn't exist or ``user`` may not read it."""

        document = self.session.get(DocumentModel, document_id)
        if document is None or document.organization_id != user.require_organization():
            return None
        if user.is_org_admin or document.owner_id == user.id:
            return document
        if document.deal_room_id is not None and document.deal_room_id in accessible_room_ids(
            self.session, user
        ):
            return document
        return None

    def can_read(self, document_id: str, user: UserPublic) -> bool:
        return self.get(document_id, user) is not None

    def find_duplicate(self, sha256: str, user: UserPublic) -> DocumentModel | None:
        """A document with identical content that ``user`` can already read, if any.

        Only readable documents count, so an upload never reveals that a colleague has a
        private copy of the same file; the uploader simply gets their own.
        """

        rows = self.session.execute(
            select(DocumentModel)
            .where(
                DocumentModel.organization_id == user.require_organization(),
                DocumentModel.sha256 == sha256,
                DocumentModel.status != "failed",
            )
            .order_by(DocumentModel.created_at)
        ).scalars()
        return next((row for row in rows if self.get(row.id, user) is not None), None)

    def next_version(self, family_id: str) -> int:
        latest = self.session.execute(
            select(func.max(DocumentModel.version)).where(DocumentModel.family_id == family_id)
        ).scalar_one()
        return int(latest or 0) + 1

    def versions(self, document: DocumentModel, user: UserPublic) -> list[DocumentModel]:
        """Every version of ``document``'s family that ``user`` may read, newest first."""

        rows = self.session.execute(
            select(DocumentModel)
            .where(
                DocumentModel.family_id == document.family_id,
                DocumentModel.organization_id == user.require_organization(),
            )
            .order_by(DocumentModel.version.desc())
        ).scalars()
        return [row for row in rows if self.get(row.id, user) is not None]

    @staticmethod
    def can_move(document: DocumentModel, user: UserPublic) -> bool:
        """Filing changes who can read the file, so only its uploader or an organization
        owner/admin may do it."""

        return user.is_org_admin or document.owner_id == user.id

    def file_in_room(
        self, document: DocumentModel, deal_room_id: str | None, actor: UserPublic
    ) -> None:
        """Move a document into a deal room, or out of every room with ``None``."""

        previous = document.deal_room_id
        document.deal_room_id = deal_room_id
        activity = ActivityRepository(self.session)
        if previous is not None and previous != deal_room_id:
            activity.record(
                actor, "document.removed_from_deal", "document", document.id,
                deal_room_id=previous,
            )
        if deal_room_id is not None and previous != deal_room_id:
            activity.record(
                actor, "document.filed", "document", document.id, deal_room_id=deal_room_id
            )
        if previous != deal_room_id:
            # The deal(s) gained or lost a document's figures: compare again.
            from pe_analyst.evidence.reconciliation import reconcile_deals

            self.session.flush()
            reconcile_deals(self.session, {previous, deal_room_id})
        self.session.commit()


def load_visible_report(
    document_id: str, user: UserPublic, session: Session, settings: Settings
) -> DocumentIntelligenceReport | None:
    """The stored report, or None when it doesn't exist *or* the user may not read it.

    Both cases look the same to the caller on purpose: a 404 must not reveal that another
    user's document exists.
    """

    if not DocumentRepository(session).can_read(document_id, user):
        return None
    return DocumentReportStore.load(document_id, settings)


__all__ = ["DocumentRepository", "load_visible_report"]
