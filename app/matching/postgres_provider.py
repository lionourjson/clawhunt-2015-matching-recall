"""PostgreSQL/pgvector vector path; CRM/TAX entity hydration stays behind a port."""
from __future__ import annotations

import re
import uuid
from typing import Callable, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.matching.models import Candidate, CandidateProvider, SourceItem

_SAFE_VIEW = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?$")


def vector_sql(view_name: str) -> str:
    """Build the scoped top-N query only for a validated integration view identifier."""
    if not _SAFE_VIEW.fullmatch(view_name):
        raise ValueError("vector view name must be a plain SQL identifier")
    return f"""SELECT company_id, 1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
FROM {view_name}
WHERE org_id = :org_id AND site_id = :site_id AND deleted_at IS NULL
ORDER BY embedding <=> CAST(:embedding AS vector), company_id
LIMIT :limit"""


class PostgresVectorPath:
    """Retrieve top-200 companies using pgvector and hydrate them through the CRM port."""

    def __init__(
        self,
        db: Session,
        hydrate: Callable[[SourceItem, Sequence[tuple[uuid.UUID, float]]], Sequence[Candidate]],
        *,
        view_name: str,
    ) -> None:
        self.db = db
        self.hydrate = hydrate
        self.sql = vector_sql(view_name)

    def candidates(self, source: SourceItem, limit: int = 200) -> Sequence[Candidate]:
        if source.embedding is None:
            return ()
        bounded_limit = min(max(limit, 0), 200)
        if bounded_limit == 0:
            return ()
        # pgvector accepts its canonical bracketed vector text representation.
        vector = "[" + ",".join(format(value, ".9g") for value in source.embedding) + "]"
        rows = self.db.execute(
            text(self.sql),
            {"embedding": vector, "org_id": source.org_id, "site_id": source.site_id, "limit": bounded_limit},
        ).all()
        ranked = [(row.company_id, float(row.similarity)) for row in rows][:bounded_limit]
        hydrated = self.hydrate(source, ranked)
        by_company = {candidate.company_id: candidate for candidate in hydrated}
        return tuple(
            Candidate(
                company_id=candidate.company_id,
                org_id=candidate.org_id,
                site_id=candidate.site_id,
                source_paths=candidate.source_paths | {"vector"},
                membership_active=candidate.membership_active,
                membership_valid_until=candidate.membership_valid_until,
                supply_item=candidate.supply_item,
                industry_ids=candidate.industry_ids,
                sector_ids=candidate.sector_ids,
                similarity=similarity,
                temporarily_not_accepting=candidate.temporarily_not_accepting,
                unsuitable_demand_ids=candidate.unsuitable_demand_ids,
                rejected_demand_types=candidate.rejected_demand_types,
                competing_company_ids=candidate.competing_company_ids,
                conflict_of_interest_company_ids=candidate.conflict_of_interest_company_ids,
            )
            for company_id, similarity in ranked
            if (candidate := by_company.get(company_id)) is not None
        )


class CRMAndTaxAdapter(CandidateProvider):
    """Adapter shell for S2-CRM/S2-TAX; implementations own pair, relation and tag queries."""

    def __init__(self, integration: CandidateProvider, vector_path: PostgresVectorPath) -> None:
        self.integration = integration
        self.vector_path = vector_path

    def load_published_source(
        self, source_item_id: uuid.UUID, *, org_id: str, site_id: str
    ) -> SourceItem | None:
        return self.integration.load_published_source(
            source_item_id, org_id=org_id, site_id=site_id
        )

    def paired_supply(self, source: SourceItem) -> Sequence[Candidate]:
        return self.integration.paired_supply(source)

    def overlapping_industry_or_sector(self, source: SourceItem) -> Sequence[Candidate]:
        return self.integration.overlapping_industry_or_sector(source)

    def vector_similar(self, source: SourceItem, limit: int) -> Sequence[Candidate]:
        return self.vector_path.candidates(source, limit)
