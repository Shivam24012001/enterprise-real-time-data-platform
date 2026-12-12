import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from pydantic import ValidationError
from pyspark.sql import SparkSession

from enterprise_platform.db.migrate import apply_migrations, connect
from enterprise_platform.ingestion.config_loader import ConfigLoader
from enterprise_platform.ingestion.models import PostgresConfig


@pytest.fixture(scope="session")
def spark():
    session = (
        SparkSession.builder.master("local[1]")
        .appName("lendpulse-tests")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "1")
        .getOrCreate()
    )
    yield session
    session.stop()


# --- Postgres ---------------------------------------------------------------
# Database tests never touch your dev database. Each one runs in a throwaway
# database (lendpulse_test_xxxxxxxx) that is dropped afterwards. If Postgres
# is not running, those tests are skipped and everything else still runs.

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"


@pytest.fixture(scope="session")
def postgres_config() -> PostgresConfig:
    try:
        config = ConfigLoader().load_environment("dev").postgres
    except ValidationError:
        pytest.skip("Postgres credentials missing. Copy .env.example to .env")
    try:
        with connect(config):
            pass
    except psycopg.OperationalError:
        pytest.skip(
            "Postgres is not reachable. Start it with: docker compose up -d postgres"
        )
    return config


def _create_database(config: PostgresConfig) -> str:
    name = f"lendpulse_test_{uuid.uuid4().hex[:8]}"
    with connect(config) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return name


def _drop_database(config: PostgresConfig, name: str) -> None:
    with connect(config) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(name)
            )
        )


@pytest.fixture
def empty_database(postgres_config: PostgresConfig) -> Iterator[psycopg.Connection]:
    """A brand-new, empty database. Used to test the migration runner itself."""
    name = _create_database(postgres_config)
    try:
        with connect(postgres_config, database=name) as conn:
            yield conn
    finally:
        _drop_database(postgres_config, name)


@pytest.fixture(scope="session")
def migrated_database(postgres_config: PostgresConfig) -> Iterator[str]:
    """One database per test run with every migration applied. Yields its name."""
    name = _create_database(postgres_config)
    try:
        with connect(postgres_config, database=name) as conn:
            apply_migrations(conn, MIGRATIONS_DIR)
        yield name
    finally:
        _drop_database(postgres_config, name)


@pytest.fixture
def db(
    postgres_config: PostgresConfig, migrated_database: str
) -> Iterator[psycopg.Connection]:
    """A connection to the migrated database. Everything a test writes is rolled
    back at the end, so tests never see each other's rows."""
    with (
        connect(postgres_config, database=migrated_database) as conn,
        conn.transaction(force_rollback=True),
    ):
        yield conn
