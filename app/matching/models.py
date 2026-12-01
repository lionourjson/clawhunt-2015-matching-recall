"""Domain records and PostgreSQL filter audit model for candidate recall."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, Sequence

from sqlalchemy import DateTime, Index, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditMixin, Base


@dataclass(frozen=True)
class SourceItem:
    id: uuid.UUID
    org_id: str
    site_id: str
    publisher_company_id: uuid.UUID
    demand_type_id: uuid.UUID
    industry_ids: frozenset[uuid.UUID] = frozenset()
    sector_ids: frozenset[uuid.UUID] = frozenset()
    embedding: tuple[float, ...] | None = None
    published: bool = True
    created_at: datetime | None = None
    competing_company_ids: frozenset[uuid.UUID] = frozenset()
    conflict_of_interest_company_ids: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True)
class SupplyItem:
    id: uuid.UUID
    published: bool
    valid_from: datetime
    valid_until: datetime | None
    matched_demand_type: bool = False
    capability_tag_ids: frozenset[uuid.UUID] = frozenset()
    confirmed_tag_ids: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True)
class Candidate:
    company_id: uuid.UUID
    org_id: str
    site_id: str
    source_paths: frozenset[str]
    membership_active: bool
    membership_valid_until: datetime | None = None
    supply_item: SupplyItem | None = None
    industry_ids: frozenset[uuid.UUID] = frozenset()
    sector_ids: frozenset[uuid.UUID] = frozenset()
    similarity: float | None = None
    temporarily_not_accepting: bool = False
    unsuitable_demand_ids: frozenset[uuid.UUID] = frozenset()
    rejected_demand_types: dict[uuid.UUID, datetime] = field(default_factory=dict)
    competing_company_ids: frozenset[uuid.UUID] = frozenset()
    conflict_of_interest_company_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def key(self) -> tuple[uuid.UUID, uuid.UUID | None]:
        return (self.company_id, self.supply_item.id if self.supply_item else None)


class CandidateProvider(Protocol):
    """CRM/TAX adapter. Implementations must scope every lookup to org and site."""

    def load_published_source(
        self, source_item_id: uuid.UUID, *, org_id: str, site_id: str
    ) -> SourceItem | None: ...

    def paired_supply(self, source: SourceItem) -> Sequence[Candidate]: ...
    def overlapping_industry_or_sector(self, source: SourceItem) -> Sequence[Candidate]: ...
    def vector_similar(self, source: SourceItem, limit: int) -> Sequence[Candidate]: ...


class FilterLog(AuditMixin, Base):
    __tablename__ = "match_filter_logs"
    __table_args__ = (
        Index("ix_match_filter_logs_scope_created", "org_id", "site_id", "source_item_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_item_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    candidate_company_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class FilterReason:
    OUTSIDE_TENANT = "outside_tenant"
    INACTIVE_MEMBERSHIP = "inactive_membership"
    INVALID_SUPPLY = "invalid_supply"
    PUBLISHER_COMPANY = "publisher_company"
    COMPETITOR_OR_CONFLICT = "competitor_or_conflict"
    UNSUITABLE = "unsuitable_for_demand"
    RECENT_REJECTION = "recent_rejection"
    NOT_ACCEPTING = "temporarily_not_accepting"


@dataclass(frozen=True)
class FilteredCandidate:
    candidate: Candidate
    reason: str
    details: dict[str, str]
