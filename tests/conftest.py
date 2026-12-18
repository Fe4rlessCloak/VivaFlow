import os
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow_t2",
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault(
    "JWT_SECRET", "test-only-jwt-secret-that-is-at-least-32-bytes"
)
os.environ.setdefault("BCRYPT_ROUNDS", "4")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from app.core.clock import get_now  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(
        self, current: datetime | None = None
    ) -> None:
        self.current = current or datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Generator[None, None, None]:
    admin_engine = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")

    yield

    engine.dispose()
    admin_engine.dispose()


@pytest.fixture(autouse=True)
def clean_database(
    migrated_database: None,
) -> Generator[None, None, None]:
    import app.models  # noqa: F401

    table_names = ", ".join(
        f'"{table.name}"' for table in Base.metadata.sorted_tables
    )
    if table_names:
        with engine.begin() as connection:
            connection.execute(
                text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE")
            )
    yield


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app(clock: FakeClock) -> Generator:
    fastapi_app.dependency_overrides[get_now] = clock.now
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def client(app, clean_database: None) -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client
