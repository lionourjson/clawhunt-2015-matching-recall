"""Ordered, deterministic hard filters for recall candidates."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.matching.models import Candidate, FilterReason, FilteredCandidate, SourceItem


RECENT_REJECTION_DAYS = 90


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return value.astimezone(timezone.utc)


def first_filter_reason(
    source: SourceItem, candidate: Candidate, now: datetime
) -> FilteredCandidate | None:
    """Return the first failed rule in documented order, or None when eligible."""
    now_utc = _as_utc(now)
    if candidate.org_id != source.org_id or candidate.site_id != source.site_id:
        return FilteredCandidate(candidate, FilterReason.OUTSIDE_TENANT, {})
    if not candidate.membership_active or (
        candidate.membership_valid_until is not None
        and _as_utc(candidate.membership_valid_until) <= now_utc
    ):
        return FilteredCandidate(candidate, FilterReason.INACTIVE_MEMBERSHIP, {})

    offer = candidate.supply_item
    if "capability" in candidate.source_paths:
        if offer is None:
            return FilteredCandidate(candidate, FilterReason.INVALID_SUPPLY, {"cause": "missing"})
        if (
            not offer.published
            or _as_utc(offer.valid_from) > now_utc
            or (offer.valid_until is not None and _as_utc(offer.valid_until) <= now_utc)
            or not offer.matched_demand_type
        ):
            return FilteredCandidate(candidate, FilterReason.INVALID_SUPPLY, {"cause": "unpublished_or_out_of_window_or_unpaired"})
        # A capability path may only rely on taxonomy tags confirmed by tag_link.
        if not offer.capability_tag_ids.issubset(offer.confirmed_tag_ids):
            return FilteredCandidate(candidate, FilterReason.INVALID_SUPPLY, {"cause": "unconfirmed_capability_tag"})

    if candidate.company_id == source.publisher_company_id:
        return FilteredCandidate(candidate, FilterReason.PUBLISHER_COMPANY, {})
    if (
        source.publisher_company_id in candidate.competing_company_ids
        or source.publisher_company_id in candidate.conflict_of_interest_company_ids
        or candidate.company_id in source.competing_company_ids
        or candidate.company_id in source.conflict_of_interest_company_ids
    ):
        return FilteredCandidate(candidate, FilterReason.COMPETITOR_OR_CONFLICT, {})
    if source.id in candidate.unsuitable_demand_ids:
        return FilteredCandidate(candidate, FilterReason.UNSUITABLE, {})

    rejected_at = candidate.rejected_demand_types.get(source.demand_type_id)
    if rejected_at is not None:
        rejected_utc = _as_utc(rejected_at)
        if now_utc - timedelta(days=RECENT_REJECTION_DAYS) <= rejected_utc <= now_utc:
            return FilteredCandidate(candidate, FilterReason.RECENT_REJECTION, {})
    if candidate.temporarily_not_accepting:
        return FilteredCandidate(candidate, FilterReason.NOT_ACCEPTING, {})
    return None
