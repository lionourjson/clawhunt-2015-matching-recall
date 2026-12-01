"""FastAPI routes for matching recall and staff-only diagnostics."""
from __future__ import annotations

import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.matching.filter_log import list_filter_logs
from app.matching.models import CandidateProvider
from app.matching.recall import recall
from app.matching.schemas import CandidateResponse, FilterLogResponse, RecallRequest

app = FastAPI(title="Membership Space Matching Recall")


def _principal(request: Request):
    principal = getattr(request.state, "authenticated_principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="authenticated identity required")
    return principal


def tenant_headers(request: Request) -> tuple[str, str, str]:
    """Read tenant and user identity from trusted authentication middleware state."""
    principal = _principal(request)
    org_id = getattr(principal, "org_id", None)
    site_id = getattr(principal, "site_id", None)
    user_id = getattr(principal, "user_id", None)
    if not all(isinstance(value, str) and 0 < len(value) <= 64 for value in (org_id, site_id, user_id)):
        raise HTTPException(status_code=401, detail="authenticated tenant identity required")
    return org_id, site_id, user_id


def staff_role(request: Request) -> str:
    """Use the role attached by trusted authentication middleware, never a caller header."""
    role = getattr(_principal(request), "role", None)
    if not isinstance(role, str):
        raise HTTPException(status_code=403, detail="staff access required")
    return role


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.post("/matching/recall", response_model=list[CandidateResponse])
def recall_route(
    payload: RecallRequest,
    request: Request,
    tenant: tuple[str, str, str] = Depends(tenant_headers),
    db: Session = Depends(get_db),
) -> list[CandidateResponse]:
    provider: CandidateProvider | None = getattr(request.app.state, "candidate_provider", None)
    if provider is None or not hasattr(provider, "load_published_source"):
        raise HTTPException(status_code=503, detail="CRM/TAX source adapter is not configured")
    org_id, site_id, _ = tenant
    source = provider.load_published_source(payload.source_item_id, org_id=org_id, site_id=site_id)
    if source is None or not source.published:
        raise HTTPException(status_code=404, detail="published source item not found")
    if source.org_id != org_id or source.site_id != site_id:
        raise HTTPException(status_code=404, detail="published source item not found")
    try:
        candidates = recall(source, provider, db)
    except (ValueError, TimeoutError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return [
        CandidateResponse(
            company_id=c.company_id,
            source_paths=sorted(c.source_paths),
            similarity=c.similarity,
        )
        for c in candidates
    ]


@app.get("/staff/matching/filter-logs/{source_item_id}", response_model=list[FilterLogResponse])
def filter_log_route(
    source_item_id: uuid.UUID,
    tenant: tuple[str, str, str] = Depends(tenant_headers),
    role: str = Depends(staff_role),
    db: Session = Depends(get_db),
) -> list[FilterLogResponse]:
    org_id, site_id, _ = tenant
    rows = list_filter_logs(
        db,
        org_id=org_id,
        site_id=site_id,
        source_item_id=source_item_id,
        role=role,
    )
    return [
        FilterLogResponse(
            source_item_id=row.source_item_id,
            candidate_company_id=row.candidate_company_id,
            reason=row.reason,
            details=row.details,
            created_at=row.created_at,
        )
        for row in rows
    ]
