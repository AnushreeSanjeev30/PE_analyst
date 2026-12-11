"""Records and reads ``activity_events``.

``record`` only adds the row to the session. The caller commits it together with the change
it describes, so an event is never written for a change that was rolled back.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pe_analyst.auth.models import UserPublic
from pe_analyst.db.models import ActivityEventModel


class ActivityRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        actor: UserPublic,
        verb: str,
        object_type: str,
        object_id: str | None = None,
        *,
        deal_room_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.record_for(
            actor.require_organization(),
            actor.id,
            verb,
            object_type,
            object_id,
            deal_room_id=deal_room_id,
            details=details,
        )

    def record_for(
        self,
        organization_id: str,
        actor_id: str | None,
        verb: str,
        object_type: str,
        object_id: str | None = None,
        *,
        deal_room_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Like ``record``, for work done outside a request (a background job), where there is
        no requesting user. ``actor_id`` is None for events the system itself caused."""

        self.session.add(
            ActivityEventModel(
                organization_id=organization_id,
                deal_room_id=deal_room_id,
                actor_id=actor_id,
                verb=verb,
                object_type=object_type,
                object_id=object_id,
                details=details,
            )
        )

    def for_deal(
        self, organization_id: str, deal_room_id: str, *, limit: int = 100
    ) -> list[ActivityEventModel]:
        """Newest first. The caller must already have checked access to the deal."""

        statement = (
            select(ActivityEventModel)
            .where(
                ActivityEventModel.organization_id == organization_id,
                ActivityEventModel.deal_room_id == deal_room_id,
            )
            .order_by(ActivityEventModel.id.desc())
            .limit(limit)
        )
        return list(self.session.execute(statement).scalars())


__all__ = ["ActivityRepository"]
