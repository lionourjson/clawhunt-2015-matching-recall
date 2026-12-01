"""Staff-only access to persisted candidate filter diagnostics."""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.matching.models import FilterLog


def list_filter_logs(
    db: Session, *, org_id: str, site_id: str, source_item_id: uuid.UUID, role: str
) -> list[FilterLog]:
    if role not in {"staff", "admin"}:
        raise HTTPException(status_code=403, detail="staff access required")
    return list(
        db.scalars(
            select(FilterLog)
            .where(
                FilterLog.org_id == org_id,
                FilterLog.site_id == site_id,
                FilterLog.source_item_id == source_item_id,
                FilterLog.deleted_at.is_(None),
            )
            .order_by(FilterLog.created_at, FilterLog.id)
        ).all()
    )
