"""Session-scoped real PostgreSQL 16 test database; tests never use SQLite."""
from __future__ import annotations

import os
import re
from collections.abc import Generator
from urllib.parse import urlsplit

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

TEST_DB_URL = os.environ.get("APP_DATABASE_TEST_URL", "")
ADMIN_DB_URL = os.environ.get("APP_DATABASE_ADMIN_URL", "")
if not TEST_DB_URL or not ADMIN_DB_URL:
    raise RuntimeError("APP_DATABASE_TEST_URL and APP_DATABASE_ADMIN_URL are required for pytest")
_test_db_name = urlsplit(TEST_DB_URL).path.lstrip("/")
if not re.fullmatch(r"clawhunt_2015_test(?:_[a-z0-9]+)?", _test_db_name):
    raise RuntimeError("pytest database must use the isolated clawhunt_2015_test name")
os.environ["APP_DATABASE_URL"] = TEST_DB_URL

from app.models.base import Base  # noqa: E402
from app.matching.models import FilterLog  # noqa: F401,E402


def _ensure_test_db() -> None:
    admin = create_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": _test_db_name},
            ).scalar()
            if not exists:
                conn.exec_driver_sql(f'CREATE DATABASE "{_test_db_name}"')
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def pg_engine() -> Generator[Engine, None, None]:
    _ensure_test_db()
    engine = create_engine(TEST_DB_URL, future=True, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(pg_engine: Engine) -> Generator[Session, None, None]:
    connection = pg_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(bind=connection, expire_on_commit=False, future=True)()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
