"""Three path candidate recall, deterministic de-duplication, ordered filters and audit."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.matching.filters import first_filter_reason
from app.matching.models import Candidate, CandidateProvider, FilterLog, SourceItem

MAX_CANDIDATES = 500
VECTOR_CANDIDATES = 200


def _validate_source(source: SourceItem) -> None:
    if not source.published:
        raise ValueError("source_item must be published")
    if not source.org_id.strip() or not source.site_id.strip():
        raise ValueError("org_id and site_id are required")
    if source.created_at is not None:
        if source.created_at.tzinfo is None or source.created_at.utcoffset() is None:
            raise ValueError("source_item.created_at must include a timezone")


def recall(
    source_item: SourceItem,
    provider: CandidateProvider,
    db: Session,
    *,
    now: datetime | None = None,
) -> list[Candidate]:
    """Return eligible candidates and stage filter evidence in the caller transaction.

    Provider failures propagate; the request/session boundary must roll the transaction
    back so a partial audit log cannot be mistaken for a complete recall.
    """
    _validate_source(source_item)
    evaluated_at = now or datetime.now(timezone.utc)
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("now must include a timezone")

    paths = (
        provider.paired_supply(source_item),
        provider.overlapping_industry_or_sector(source_item),
        tuple(provider.vector_similar(source_item, VECTOR_CANDIDATES))[:VECTOR_CANDIDATES],
    )
    union: dict[tuple, Candidate] = {}
    for candidates in paths:
        for candidate in candidates:
            previous = union.get(candidate.key)
            if previous is None:
                union[candidate.key] = candidate
                continue
            valid_until = [
                value for value in (previous.membership_valid_until, candidate.membership_valid_until)
                if value is not None
            ]
            rejected = dict(previous.rejected_demand_types)
            rejected.update(candidate.rejected_demand_types)
            union[candidate.key] = replace(
                previous,
                source_paths=previous.source_paths | candidate.source_paths,
                membership_active=previous.membership_active and candidate.membership_active,
                membership_valid_until=min(valid_until) if valid_until else None,
                industry_ids=previous.industry_ids | candidate.industry_ids,
                sector_ids=previous.sector_ids | candidate.sector_ids,
                similarity=max(
                    (value for value in (previous.similarity, candidate.similarity) if value is not None),
                    default=None,
                ),
                temporarily_not_accepting=(
                    previous.temporarily_not_accepting or candidate.temporarily_not_accepting
                ),
                unsuitable_demand_ids=previous.unsuitable_demand_ids | candidate.unsuitable_demand_ids,
                rejected_demand_types=rejected,
                competing_company_ids=previous.competing_company_ids | candidate.competing_company_ids,
                conflict_of_interest_company_ids=(
                    previous.conflict_of_interest_company_ids | candidate.conflict_of_interest_company_ids
                ),
            )

    # The cap applies to the de-duplicated union before hard filters, preserving path order.
    bounded_union = tuple(union.values())[:MAX_CANDIDATES]
    eligible: list[Candidate] = []
    for candidate in bounded_union:
        filtered = first_filter_reason(source_item, candidate, evaluated_at)
        if filtered is None:
            eligible.append(candidate)
            continue
        db.add(
            FilterLog(
                org_id=source_item.org_id,
                site_id=source_item.site_id,
                source_item_id=source_item.id,
                candidate_company_id=candidate.company_id,
                reason=filtered.reason,
                details=filtered.details,
                created_by="recall-service",
            )
        )
    db.flush()
    return eligible
