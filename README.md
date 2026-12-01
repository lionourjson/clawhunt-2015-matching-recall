# Matching recall and hard filters

Python 3.11+ service code for `recall(source_item)`, backed by SQLAlchemy 2 and PostgreSQL 16. CRM and taxonomy records are ports supplied by the S2-CRM/S2-TAX integration; test fixtures use only generated UUIDs and synthetic membership data.

## Recall path and filter order

`POST /matching/recall` accepts a source item ID. The CRM/TAX adapter loads it within the request's `org_id` and `site_id`; unpublished or out-of-scope items return 404. The recall service then collects candidates in this order:

1. Supply and demand type pairings. Only confirmed taxonomy tag links may populate the candidate's `confirmed_tag_ids`.
2. Companies with an industry or sector intersection.
3. PostgreSQL pgvector similarity, ordered by distance, with a maximum of 200 rows.

The union is de-duplicated by company and supply item, merges provenance and risk flags, preserves path order, and is truncated to 500 before filtering. The hard-filter chain then checks tenant/site scope, active membership, published and in-window supply validity, publisher self-match, competition/conflict in either relationship direction, unsuitable marks for this source, matching demand-type rejections in the last 90 days, and temporary refusal of introductions. A rejected candidate gets its first matching reason recorded in `match_filter_logs` in the same SQLAlchemy transaction as the recall request. A provider/database error propagates and the request dependency rolls the transaction back.

Employees use `GET /staff/matching/filter-logs/{source_item_id}`. The route and query function reject callers whose authenticated role is not `staff` or `admin`, and every query is scoped to the caller's organization and site. `tenant_headers` and `staff_role` read a principal set in trusted authentication middleware; requests that only send tenant or role headers are rejected. Connect that principal state to the platform SSO middleware before deployment.

## Integration contract

- Inject a `CandidateProvider` as `app.state.candidate_provider`. It must load only published source records for the requested org/site; its candidate queries must scope to the same org/site. Represent relationships from both endpoints in `SourceItem.competing_company_ids` / `conflict_of_interest_company_ids` and the corresponding candidate fields.
- Pairing/tag queries must use confirmed `tag_link` data only. Candidate records carry the CRM/TAX-derived membership, supply validity, relationship, refusal, and suitability facts consumed by the filters.
- `PostgresVectorPath` queries a configured, trusted view name through a validated SQL identifier. The view needs `org_id`, `site_id`, `deleted_at`, `company_id`, and a pgvector `embedding` column. The vector extension and view are owned by the S2 integration. Hydration returns the CRM candidate facts for the ranked company IDs.
- Connect `request.state.authenticated_principal` to the platform authentication middleware, which supplies `org_id`, `site_id`, `user_id`, and `role`. No CRM/TAX full object model, UI, real customer data, or customer-cloud deployment is included.

## Run locally

Set `APP_DATABASE_URL` to the service PostgreSQL database. Configure `APP_DATABASE_ADMIN_URL` and `APP_DATABASE_TEST_URL` for tests; the test URL database name must be `clawhunt_2015_test` or a suffixed isolated variant. The test fixture uses that URL for `APP_DATABASE_URL`, creates the isolated database if needed, and never uses SQLite. All connection strings and secrets are read from environment variables; keep database passwords outside the repository.

```sh
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m pytest -q
python -m uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT"
```

PostgreSQL 16 with the pgvector extension is needed for the live vector path. The service migration creates the filter audit table; the S2 integration supplies the vector view and CRM/TAX adapter.

## Project files

- `app/matching/recall.py`: source validation, 3-path union, de-duplication, cap, ordered filters and transaction-bound reason writes.
- `app/matching/filters.py`: membership, supply, publisher, relationship, unsuitable/rejection, and refusal checks.
- `app/matching/postgres_provider.py`: tenant-scoped pgvector top-200 query and CRM/TAX adapter shell.
- `app/matching/filter_log.py`: staff-only scoped diagnostics.
- `app/matching/models.py`: request-domain types, provider contract and PostgreSQL JSONB audit model.
- `alembic/versions/0001_initial.py`: PostgreSQL filter-log migration.
- `tests/test_matching.py`: hard-filter reasons, time boundaries, tags, path union, vector limit, 500 cap, staff visibility and SQL query safeguards.
