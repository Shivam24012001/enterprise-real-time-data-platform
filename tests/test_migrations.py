"""Tests for the migration runner (E1-1).

The first group needs no database: it checks how files are found and how the
history is validated. The second group runs against a throwaway Postgres
database and is skipped if Postgres is not running.
"""

from pathlib import Path

import pytest

from enterprise_platform.db.migrate import (
    MigrationError,
    applied_migrations,
    apply_migrations,
    discover_migrations,
    pending_migrations,
)


def write(folder: Path, filename: str, sql: str = "SELECT 1;") -> None:
    (folder / filename).write_text(sql, encoding="utf-8")


# --- finding files (no database) ---------------------------------------------


def test_discover_returns_files_in_version_order(tmp_path):
    write(tmp_path, "0002_second.sql")
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0010_tenth.sql")

    versions = [m.version for m in discover_migrations(tmp_path)]

    assert versions == ["0001", "0002", "0010"]


def test_discover_ignores_files_that_are_not_sql(tmp_path):
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "README.md", "notes")

    assert [m.filename for m in discover_migrations(tmp_path)] == ["0001_first.sql"]


@pytest.mark.parametrize(
    "bad_name",
    ["1_first.sql", "0001-first.sql", "0001_First.sql", "0001_.sql", "first.sql"],
)
def test_discover_rejects_badly_named_files(tmp_path, bad_name):
    write(tmp_path, bad_name)

    with pytest.raises(MigrationError, match="Bad migration file name"):
        discover_migrations(tmp_path)


def test_discover_rejects_two_files_with_the_same_version(tmp_path):
    write(tmp_path, "0003_loans.sql")
    write(tmp_path, "0003_loan_applications.sql")

    with pytest.raises(MigrationError, match="used twice"):
        discover_migrations(tmp_path)


def test_checksum_changes_when_the_file_changes(tmp_path):
    write(tmp_path, "0001_first.sql", "SELECT 1;")
    before = discover_migrations(tmp_path)[0].checksum

    write(tmp_path, "0001_first.sql", "SELECT 2;")
    after = discover_migrations(tmp_path)[0].checksum

    assert before != after


# --- checking history (no database) -------------------------------------------


def test_pending_skips_what_is_already_applied(tmp_path):
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0002_second.sql")
    migrations = discover_migrations(tmp_path)
    applied = {"0001": migrations[0].checksum}

    assert [m.version for m in pending_migrations(migrations, applied)] == ["0002"]


def test_pending_refuses_an_applied_file_that_was_edited(tmp_path):
    write(tmp_path, "0001_first.sql")
    migrations = discover_migrations(tmp_path)

    with pytest.raises(MigrationError, match="changed after it was applied"):
        pending_migrations(migrations, {"0001": "checksum-of-the-old-file"})


def test_pending_refuses_when_an_applied_file_is_missing(tmp_path):
    write(tmp_path, "0002_second.sql")
    migrations = discover_migrations(tmp_path)

    with pytest.raises(MigrationError, match="file is missing"):
        pending_migrations(migrations, {"0001": "abc", "0002": migrations[0].checksum})


def test_pending_refuses_a_new_file_older_than_the_latest_applied(tmp_path):
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0002_second.sql")
    migrations = discover_migrations(tmp_path)
    applied = {"0002": migrations[1].checksum}

    with pytest.raises(MigrationError, match="older than the latest applied"):
        pending_migrations(migrations, applied)


# --- running against Postgres ---------------------------------------------------


def test_apply_runs_every_file_once_and_records_it(empty_database, tmp_path):
    write(tmp_path, "0001_schema.sql", "CREATE SCHEMA demo;")
    write(tmp_path, "0002_table.sql", "CREATE TABLE demo.t (id INT);")

    first_run = apply_migrations(empty_database, tmp_path)
    second_run = apply_migrations(empty_database, tmp_path)

    assert [m.version for m in first_run] == ["0001", "0002"]
    assert second_run == []
    assert set(applied_migrations(empty_database)) == {"0001", "0002"}


def test_a_failing_file_is_rolled_back_completely(empty_database, tmp_path):
    write(tmp_path, "0001_good.sql", "CREATE TABLE good (id INT);")
    write(
        tmp_path,
        "0002_bad.sql",
        "CREATE TABLE half_done (id INT); SELECT * FROM no_such_table;",
    )

    with pytest.raises(MigrationError, match="0002_bad.sql failed"):
        apply_migrations(empty_database, tmp_path)

    exists = empty_database.execute("SELECT to_regclass('half_done')").fetchone()[0]
    assert exists is None, "the first statement of the failed file must be undone too"
    assert set(applied_migrations(empty_database)) == {"0001"}
