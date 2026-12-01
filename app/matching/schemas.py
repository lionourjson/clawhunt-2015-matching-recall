"""HTTP schemas; tenant scope and caller identity come only from request headers."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RecallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_item_id: uuid.UUID


class CandidateResponse(BaseModel):
    company_id: uuid.UUID
    source_paths: list[str]
    similarity: float | None = None


class FilterLogResponse(BaseModel):
    source_item_id: uuid.UUID
    candidate_company_id: uuid.UUID
    reason: str
    details: dict
    created_at: datetime
