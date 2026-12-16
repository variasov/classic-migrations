from unittest.mock import MagicMock

import pytest

from classic.migrations.exceptions import BadMigration
from classic.migrations.migrations import Migration, MigrationsCollection
from classic.migrations.migrator import Migrator


@pytest.fixture
def setup_go(tmp_path):
    (tmp_path / "a.sql").write_text(
        "-- transactional: true\nselect 1;\nselect 2;\ngo\nselect 3", encoding="utf-8"
    )
    (tmp_path / "a.rollback.sql").write_text("select 4\ngo\nselect 5", encoding="utf-8")
    (tmp_path / "pre-apply.sql").write_text("select 6\ngo\nselect 7", encoding="utf-8")
    collection = MigrationsCollection(tmp_path, driver="pymssql")
    migrator = Migrator("pymssql")
    backend = MagicMock()
    migrator._backend = backend
    cursor = backend.cursor.return_value
    cursor.nextset.return_value = None
    return collection, migrator, backend, cursor


def test_apply_and_rollback_load(setup_go):
    collection, _, _, _ = setup_go
    migration = collection.list()[0]
    assert migration.transactional
    assert len(migration.apply_statements) == 2
    assert "select 1;\nselect 2;" in migration.apply_statements[0]
    assert len(migration.rollback_statements) == 2
    hook = collection._get_hooks()["pre-apply"][0]
    hook.load()
    assert len(hook.statements) == 2


def test_execution(setup_go):
    collection, migrator, backend, cursor = setup_go
    hooks = collection._get_hooks()
    migrator.apply(collection.list(), hooks)
    assert cursor.execute.call_count == 4
    assert cursor.nextset.call_count == 4
    backend.mark.assert_called_once_with("a", "APPLIED")
    cursor.reset_mock()
    migrator.rollback(collection.list(), hooks)
    assert cursor.execute.call_count == 2
    backend.mark.assert_called_with("a", "ROLLED_BACK")


@pytest.mark.parametrize("operation", ["apply", "rollback"])
def test_late_result_error_prevents_history(setup_go, operation):
    collection, migrator, backend, cursor = setup_go
    cursor.nextset.side_effect = RuntimeError("late SQL error")
    with pytest.raises(RuntimeError):
        getattr(migrator, operation)(collection.list(), {})
    backend.mark.assert_not_called()


def test_legacy_api_fails_closed(setup_go, tmp_path):
    _, migrator, backend, _ = setup_go
    old = Migration("a", str(tmp_path / "a.sql"))
    with pytest.raises(BadMigration):
        migrator.apply([old], {})
    backend.mark.assert_not_called()


def test_other_backend_unchanged(tmp_path):
    (tmp_path / "a.sql").write_text("select 1; select 2;", encoding="utf-8")
    old = MigrationsCollection(tmp_path, driver="sqlite3")
    assert old.list()[0].apply_statements == ["select 1;", "select 2;"]


def test_cli_selects_mssql_parser(tmp_path, monkeypatch):
    from classic.migrations.cli import CLI

    (tmp_path / "a.sql").write_text("select 1\ngo\nselect 2", encoding="utf-8")
    monkeypatch.setenv("DATABASE_DRIVER", "pymssql")
    monkeypatch.setenv("SOURCES", str(tmp_path))
    collection = CLI().collection
    assert collection.driver == "pymssql"
    assert len(collection.list()[0].apply_statements) == 2


def test_invalid_go_reports_file(setup_go, tmp_path):
    collection, _, _, _ = setup_go
    (tmp_path / "a.sql").write_text("select 1\ngo 0", encoding="utf-8")
    with pytest.raises(BadMigration, match=r"a\.sql: line 2"):
        collection.list()


def test_fake_does_not_require_mssql_parser(setup_go, tmp_path):
    _, migrator, backend, cursor = setup_go
    old = Migration("a", str(tmp_path / "a.sql"))
    migrator.apply([old], {}, fake=True)
    cursor.execute.assert_not_called()
    backend.mark.assert_called_once_with("a", "APPLIED")
