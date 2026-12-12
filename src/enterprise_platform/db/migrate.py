"""Apply the SQL files in db/migrations to Postgres, in order, exactly once.

Usage (from the repo root):
    python -m enterprise_platform.db.migrate           # apply pending migrations
    python -m enterprise_platform.db.migrate --status  # list them, change nothing

Rules for migration files:
    * Name them NNNN_snake_case.sql (0003_loan_applications.sql).
    * Never edit a file after it has been applied anywhere. Add a new file instead.
    * Do not write BEGIN or COMMIT. The runner wraps each file in its own transaction.
"""

import argparse
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from loguru import logger

from enterprise_platform.ingestion.config_loader import ConfigLoader
from enterprise_platform.ingestion.models import PostgresConfig

MIGRATIONS_DIR = Path("db/migrations")
FILENAME_PATTERN = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")

# Any fixed number works, as long as every copy of the runner uses the same one.
# Two runners started at the same time queue on this lock instead of racing.
MIGRATION_LOCK_ID = 20_261_207

TRACKING_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version     TEXT PRIMARY KEY,
    filename    TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


class MigrationError(Exception):
    """A migration file, or the migration history in the database, is not valid."""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    path: Path
    sql: str
    checksum: str

    @property
    def filename(self) -> str:
        return self.path.name


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Read every .sql file in the folder, check its name and return them in order."""
    if not directory.is_dir():
        raise MigrationError(f"Migrations folder not found: {directory}")

    migrations: list[Migration] = []
    seen: dict[str, str] = {}

    for path in sorted(directory.glob("*.sql")):
        match = FILENAME_PATTERN.match(path.name)
        if match is None:
            raise MigrationError(
                f"Bad migration file name: {path.name} (expected NNNN_snake_case.sql)"
            )

        version, name = match.groups()
        if version in seen:
            raise MigrationError(
                f"Version {version} is used twice: {seen[version]} and {path.name}"
            )
        seen[version] = path.name

        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        migrations.append(Migration(version, name, path, sql, checksum))

    return migrations


def pending_migrations(
    migrations: list[Migration],
    applied: dict[str, str],
) -> list[Migration]:
    """Return the migrations still to run, after checking the history is consistent.

    `applied` maps version -> checksum, as stored in schema_migrations.
    """
    on_disk = {migration.version: migration for migration in migrations}

    for version, checksum in applied.items():
        migration = on_disk.get(version)
        if migration is None:
            raise MigrationError(
                f"Migration {version} was applied but its file is missing"
            )
        if migration.checksum != checksum:
            raise MigrationError(
                f"{migration.filename} changed after it was applied. "
                "Never edit an applied migration; add a new file instead."
            )

    pending = [m for m in migrations if m.version not in applied]

    latest_applied = max(applied, default="0000")
    for migration in pending:
        if migration.version < latest_applied:
            raise MigrationError(
                f"{migration.filename} is older than the latest applied version "
                f"{latest_applied}. Renumber it after {latest_applied}."
            )

    return pending


def connect(config: PostgresConfig, database: str | None = None) -> psycopg.Connection:
    """Open an autocommit connection. Transactions are opened explicitly."""
    return psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=database or config.database,
        user=config.user,
        password=config.password,
        autocommit=True,
        connect_timeout=5,
    )


def applied_migrations(conn: psycopg.Connection) -> dict[str, str]:
    """Return version -> checksum for everything already applied (empty if none)."""
    exists = conn.execute("SELECT to_regclass('public.schema_migrations')").fetchone()[
        0
    ]
    if exists is None:
        return {}
    rows = conn.execute(
        "SELECT version, checksum FROM public.schema_migrations"
    ).fetchall()
    return dict(rows)


def apply_migrations(
    conn: psycopg.Connection,
    directory: Path = MIGRATIONS_DIR,
) -> list[Migration]:
    """Apply pending migrations, one transaction per file. Return what ran."""
    migrations = discover_migrations(directory)

    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_ID,))
    try:
        conn.execute(TRACKING_TABLE_DDL)
        pending = pending_migrations(migrations, applied_migrations(conn))

        for migration in pending:
            logger.info("Applying {}", migration.filename)
            try:
                with conn.transaction():
                    conn.execute(migration.sql)
                    conn.execute(
                        "INSERT INTO public.schema_migrations"
                        " (version, filename, checksum) VALUES (%s, %s, %s)",
                        (migration.version, migration.filename, migration.checksum),
                    )
            except psycopg.Error as error:
                raise MigrationError(
                    f"{migration.filename} failed and was rolled back: {error}"
                ) from error

        return pending
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_ID,))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply LendPulse database migrations.")
    parser.add_argument(
        "--env", default="dev", help="configs/environments/<env>.yaml to use"
    )
    parser.add_argument(
        "--dir", type=Path, default=MIGRATIONS_DIR, help="migrations folder"
    )
    parser.add_argument(
        "--status", action="store_true", help="list migrations, change nothing"
    )
    args = parser.parse_args(argv)

    config = ConfigLoader().load_environment(args.env).postgres

    try:
        with connect(config) as conn:
            if args.status:
                applied = applied_migrations(conn)
                for migration in discover_migrations(args.dir):
                    state = "applied" if migration.version in applied else "pending"
                    logger.info("{:<8} {}", state, migration.filename)
                return 0

            done = apply_migrations(conn, args.dir)
    except psycopg.OperationalError as error:
        logger.error("Cannot connect to Postgres. Is it running? {}", error)
        return 1
    except MigrationError as error:
        logger.error("{}", error)
        return 1

    if done:
        logger.success("Applied {} migration(s)", len(done))
    else:
        logger.info("Database is up to date, nothing to apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
