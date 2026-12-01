from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException
from sqlalchemy import select

from app.matching.filter_log import list_filter_logs
from app.matching.models import Candidate, FilterLog, SourceItem, SupplyItem
from app.matching.postgres_provider import vector_sql
from app.matching.recall import MAX_CANDIDATES, VECTOR_CANDIDATES, recall

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
ORG = "org-test"
SITE = "site-test"


class StubProvider:
    def __init__(self, paired=(), overlapping=(), vector=()):
        self.paired = tuple(paired)
        self.overlapping = tuple(overlapping)
        self.vector = tuple(vector)
        self.vector_limit = None

    def paired_supply(self, source):
        return self.paired

    def overlapping_industry_or_sector(self, source):
        return self.overlapping

    def vector_similar(self, source, limit):
        self.vector_limit = limit
        return self.vector


def source(**overrides) -> SourceItem:
    values = dict(
        id=uuid.uuid4(),
        org_id=ORG,
        site_id=SITE,
        publisher_company_id=uuid.uuid4(),
        demand_type_id=uuid.uuid4(),
        industry_ids=frozenset({uuid.uuid4()}),
        sector_ids=frozenset(),
        embedding=(0.1, 0.2),
        published=True,
        created_at=NOW,
    )
    values.update(overrides)
    return SourceItem(**values)


def candidate(src: SourceItem, **overrides) -> Candidate:
    values = dict(
        company_id=uuid.uuid4(),
        org_id=src.org_id,
        site_id=src.site_id,
        source_paths=frozenset({"industry"}),
        membership_active=True,
        industry_ids=src.industry_ids,
    )
    values.update(overrides)
    return Candidate(**values)


def supply(**overrides) -> SupplyItem:
    values = dict(
        id=uuid.uuid4(),
        published=True,
        valid_from=NOW - timedelta(days=2),
        valid_until=NOW + timedelta(days=1),
        matched_demand_type=True,
        capability_tag_ids=frozenset(),
        confirmed_tag_ids=frozenset(),
    )
    values.update(overrides)
    return SupplyItem(**values)


@pytest.mark.parametrize(
    ("reason", "make_candidate"),
    [
        ("inactive_membership", lambda s: candidate(s, membership_active=False)),
        (
            "invalid_supply",
            lambda s: candidate(
                s,
                source_paths=frozenset({"capability"}),
                supply_item=supply(published=False),
            ),
        ),
        ("publisher_company", lambda s: candidate(s, company_id=s.publisher_company_id)),
        (
            "competitor_or_conflict",
            lambda s: candidate(s, competing_company_ids=frozenset({s.publisher_company_id})),
        ),
        (
            "competitor_or_conflict",
            lambda s: candidate(s, conflict_of_interest_company_ids=frozenset({s.publisher_company_id})),
        ),
        ("unsuitable_for_demand", lambda s: candidate(s, unsuitable_demand_ids=frozenset({s.id}))),
        (
            "recent_rejection",
            lambda s: candidate(s, rejected_demand_types={s.demand_type_id: NOW - timedelta(days=89)}),
        ),
        ("temporarily_not_accepting", lambda s: candidate(s, temporarily_not_accepting=True)),
    ],
)
def test_each_hard_filter_is_logged(db_session, reason, make_candidate):
    src = source()
    provider = StubProvider(overlapping=[make_candidate(src)])

    result = recall(src, provider, db_session, now=NOW)

    assert result == []
    logs = db_session.scalars(select(FilterLog)).all()
    assert len(logs) == 1
    assert logs[0].reason == reason
    assert logs[0].candidate_company_id == provider.overlapping[0].company_id


def test_active_membership_and_supply_date_boundaries(db_session):
    src = source()
    membership_expired = candidate(src, membership_valid_until=NOW)
    supply_just_expired = candidate(
        src,
        source_paths=frozenset({"capability"}),
        supply_item=supply(valid_until=NOW),
    )
    supply_not_yet_active = candidate(
        src,
        source_paths=frozenset({"capability"}),
        supply_item=supply(valid_from=NOW + timedelta(seconds=1)),
    )
    provider = StubProvider(overlapping=[membership_expired, supply_just_expired, supply_not_yet_active])

    assert recall(src, provider, db_session, now=NOW) == []
    reasons = {row.reason for row in db_session.scalars(select(FilterLog)).all()}
    assert reasons == {"inactive_membership", "invalid_supply"}


def test_reverse_relationship_is_filtered(db_session):
    candidate_company_id = uuid.uuid4()
    src = source(competing_company_ids=frozenset({candidate_company_id}))
    reverse_conflict = candidate(src, company_id=candidate_company_id)
    assert recall(src, StubProvider(overlapping=[reverse_conflict]), db_session, now=NOW) == []
    assert db_session.scalars(select(FilterLog.reason)).one() == "competitor_or_conflict"


def test_rejection_at_90_day_boundary_is_filtered_but_older_is_kept(db_session):
    src = source()
    boundary = candidate(src, rejected_demand_types={src.demand_type_id: NOW - timedelta(days=90)})
    older = candidate(src, rejected_demand_types={src.demand_type_id: NOW - timedelta(days=91)})
    result = recall(src, StubProvider(overlapping=[boundary, older]), db_session, now=NOW)
    assert [item.company_id for item in result] == [older.company_id]
    assert db_session.scalars(select(FilterLog.reason)).one() == "recent_rejection"


def test_unconfirmed_ai_capability_tag_does_not_recall_candidate(db_session):
    src = source()
    ai_tag = uuid.uuid4()
    item = supply(
        matched_demand_type=True,
        capability_tag_ids=frozenset({ai_tag}),
        confirmed_tag_ids=frozenset(),
    )
    proposed = candidate(src, source_paths=frozenset({"capability"}), supply_item=item)

    assert recall(src, StubProvider(paired=[proposed]), db_session, now=NOW) == []
    log = db_session.scalars(select(FilterLog)).one()
    assert log.reason == "invalid_supply"
    assert log.details["cause"] == "unconfirmed_capability_tag"


def test_three_path_union_deduplicates_and_uses_top_200_vector_limit(db_session):
    src = source()
    shared_company = uuid.uuid4()
    shared_id = uuid.uuid4()
    pair = candidate(
        src,
        company_id=shared_company,
        source_paths=frozenset({"capability"}),
        supply_item=supply(id=shared_id),
    )
    industry = candidate(
        src,
        company_id=shared_company,
        source_paths=frozenset({"industry"}),
        supply_item=supply(id=shared_id),
    )
    vector = candidate(
        src,
        company_id=shared_company,
        source_paths=frozenset({"vector"}),
        supply_item=supply(id=shared_id),
        similarity=0.97,
    )
    provider = StubProvider(paired=[pair], overlapping=[industry], vector=[vector])

    result = recall(src, provider, db_session, now=NOW)

    assert len(result) == 1
    assert result[0].source_paths == {"capability", "industry", "vector"}
    assert result[0].similarity == 0.97
    assert provider.vector_limit == VECTOR_CANDIDATES == 200


@pytest.mark.parametrize("count", [MAX_CANDIDATES, MAX_CANDIDATES + 1])
def test_union_is_capped_at_500_before_filtering(db_session, count):
    src = source()
    candidates = [candidate(src) for _ in range(count)]
    provider = StubProvider(overlapping=candidates)

    result = recall(src, provider, db_session, now=NOW)

    assert len(result) == min(count, MAX_CANDIDATES) == 500


def test_unpublished_source_and_naive_dates_are_rejected(db_session):
    src = source(published=False)
    with pytest.raises(ValueError, match="published"):
        recall(src, StubProvider(), db_session, now=NOW)
    with pytest.raises(ValueError, match="timezone"):
        recall(source(), StubProvider(), db_session, now=datetime(2026, 12, 1, 12))


def test_filter_logs_are_staff_only_and_scoped_to_org_site(db_session):
    src = source()
    row = FilterLog(
        org_id=ORG,
        site_id=SITE,
        source_item_id=src.id,
        candidate_company_id=uuid.uuid4(),
        reason="publisher_company",
        details={},
        created_by="recall-service",
    )
    db_session.add(row)
    db_session.flush()

    with pytest.raises(HTTPException) as denied:
        list_filter_logs(db_session, org_id=ORG, site_id=SITE, source_item_id=src.id, role="member")
    assert denied.value.status_code == 403
    visible = list_filter_logs(db_session, org_id=ORG, site_id=SITE, source_item_id=src.id, role="staff")
    hidden = list_filter_logs(db_session, org_id=ORG, site_id="other-site", source_item_id=src.id, role="staff")
    assert [item.id for item in visible] == [row.id]
    assert hidden == []


def test_vector_view_identifier_is_validated_and_query_is_tenant_scoped():
    sql = vector_sql("matching.company_embeddings")
    assert "org_id = :org_id AND site_id = :site_id" in sql
    assert "embedding <=> CAST(:embedding AS vector)" in sql
    assert "LIMIT :limit" in sql
    with pytest.raises(ValueError, match="identifier"):
        vector_sql("matching.company_embeddings; DROP TABLE x")


def test_staff_endpoint_ignores_caller_supplied_role_and_tenant_headers():
    from app.main import app

    client = TestClient(app)
    response = client.get(
        f"/staff/matching/filter-logs/{uuid.uuid4()}",
        headers={
            "X-Org-Id": ORG,
            "X-Site-Id": SITE,
            "X-User-Id": "fake-user",
            "X-User-Role": "staff",
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "authenticated identity required"


def test_postgres_vector_path_caps_query_and_preserves_ranked_similarity():
    from app.matching.postgres_provider import PostgresVectorPath

    src = source()
    ranked_ids = [uuid.uuid4() for _ in range(VECTOR_CANDIDATES + 5)]
    rows = [
        type("VectorRow", (), {"company_id": company_id, "similarity": 1.0 - index / 1000})()
        for index, company_id in enumerate(ranked_ids)
    ]

    class Result:
        def all(self):
            return rows

    class Database:
        params = None

        def execute(self, query, params):
            self.params = params
            return Result()

    db = Database()
    hydrated = [candidate(src, company_id=company_id) for company_id in ranked_ids]
    path = PostgresVectorPath(db, lambda _source, _ranked: hydrated, view_name="matching.embeddings")

    result = path.candidates(src, limit=10_000)

    assert db.params["limit"] == VECTOR_CANDIDATES == 200
    assert len(result) == VECTOR_CANDIDATES
    assert [item.company_id for item in result] == ranked_ids[:VECTOR_CANDIDATES]
    assert [item.similarity for item in result] == [1.0 - index / 1000 for index in range(VECTOR_CANDIDATES)]
    assert all(item.source_paths == {"industry", "vector"} for item in result)


def test_empty_candidate_sources_return_empty_list(db_session):
    src = source(embedding=None, industry_ids=frozenset(), sector_ids=frozenset())
    assert recall(src, StubProvider(), db_session, now=NOW) == []
    assert db_session.scalars(select(FilterLog)).all() == []


def test_cross_tenant_candidate_is_filtered_and_logged(db_session):
    src = source()
    out_of_scope = candidate(src, site_id="other-site")
    assert recall(src, StubProvider(overlapping=[out_of_scope]), db_session, now=NOW) == []
    log = db_session.scalars(select(FilterLog)).one()
    assert log.reason == "outside_tenant"


def test_provider_timeout_propagates_without_partial_filter_logs(db_session):
    class FailingProvider(StubProvider):
        def overlapping_industry_or_sector(self, source):
            raise TimeoutError("CRM adapter timed out")

    with pytest.raises(TimeoutError, match="timed out"):
        recall(source(), FailingProvider(), db_session, now=NOW)
    assert db_session.scalars(select(FilterLog)).all() == []


def test_recall_request_rejects_malformed_uuid_and_extra_fields():
    from pydantic import ValidationError

    from app.matching.schemas import RecallRequest

    with pytest.raises(ValidationError):
        RecallRequest(source_item_id="not-a-uuid")
    with pytest.raises(ValidationError):
        RecallRequest(source_item_id=uuid.uuid4(), org_id=ORG)


def test_concurrent_recalls_append_independent_filter_audit_rows(pg_engine):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy.orm import Session

    src = source()
    filtered = candidate(src, company_id=src.publisher_company_id)

    def run_recall():
        with Session(pg_engine) as session:
            result = recall(src, StubProvider(overlapping=[filtered]), session, now=NOW)
            session.commit()
            return result

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: run_recall(), range(2)))
        assert outcomes == [[], []]
        with Session(pg_engine) as session:
            rows = session.scalars(
                select(FilterLog).where(FilterLog.source_item_id == src.id)
            ).all()
            assert len(rows) == 2
            session.query(FilterLog).filter(FilterLog.source_item_id == src.id).delete()
            session.commit()
    finally:
        with Session(pg_engine) as session:
            session.query(FilterLog).filter(FilterLog.source_item_id == src.id).delete()
            session.commit()
