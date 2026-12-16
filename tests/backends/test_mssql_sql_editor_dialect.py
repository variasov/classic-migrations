from unittest.mock import MagicMock

import pytest

from classic.migrations import MigrationsCollection, Migrator
from classic.migrations.backends.base import Backend
from classic.migrations.backends.mssql_sql_editor_dialect import (
    MSSQLSQLEditorDialectBackend,
)
from classic.migrations.backends.pymssql import PyMSSQLBackend
from classic.migrations.exceptions import BadMigration


def test_backend_registration():
    assert Backend.get_implementation("pymssql") is PyMSSQLBackend
    assert Backend.get_implementation("mssql_sql_editor_dialect") is MSSQLSQLEditorDialectBackend


def test_migration_and_hook_keep_original_batches(tmp_path):
    apply_sql = "-- transactional: true\ndeclare @i int = 1;\nselect @i;\ngo\nselect 2"
    (tmp_path / "a.sql").write_text(apply_sql, encoding="utf-8")
    (tmp_path / "a.rollback.sql").write_text("select 3\ngo\nselect 4", encoding="utf-8")
    (tmp_path / "pre-apply.sql").write_text("select 5\ngo\nselect 6", encoding="utf-8")
    collection = MigrationsCollection(tmp_path)
    hooks, migrations = collection.to_apply([])
    migration = migrations[0]
    backend = object.__new__(MSSQLSQLEditorDialectBackend)
    assert migration.transactional is True
    assert backend.prepare_statements(migration.apply_statements) == [
        "-- transactional: true\ndeclare @i int = 1;\nselect @i;\n", "select 2"
    ]
    assert backend.prepare_statements(migration.rollback_statements) == ["select 3\n", "select 4"]
    hook = hooks["pre-apply"][0]
    hook.load()
    assert backend.prepare_statements(hook.statements) == ["select 5\n", "select 6"]


def test_default_backend_retains_legacy_split(tmp_path):
    (tmp_path / "a.sql").write_text("select 1; select 2;", encoding="utf-8")
    statements = MigrationsCollection(tmp_path).list()[0].apply_statements
    assert statements == ["select 1;", "select 2;"]
    assert object.__new__(PyMSSQLBackend).prepare_statements(statements) is statements


def test_invalid_delimiter(tmp_path):
    (tmp_path / "a.sql").write_text("select 1\ngo 0", encoding="utf-8")
    statements = MigrationsCollection(tmp_path).list()[0].apply_statements
    with pytest.raises(BadMigration, match="line 2"):
        object.__new__(MSSQLSQLEditorDialectBackend).prepare_statements(statements)


def test_late_error_propagates(monkeypatch):
    backend = object.__new__(MSSQLSQLEditorDialectBackend)
    cursor = MagicMock()
    cursor.nextset.side_effect = RuntimeError("late SQL error")
    monkeypatch.setattr(backend, "cursor", lambda: cursor)
    with pytest.raises(RuntimeError, match="late SQL error"):
        backend.execute_statement("select 1; throw 50000, 'error', 1")
    cursor.close.assert_called_once()


@pytest.mark.parametrize("operation", ["apply", "rollback"])
def test_migrator_delegates_batches(tmp_path, operation):
    (tmp_path / "a.sql").write_text("select 1;\nselect 2;\ngo\nselect 3", encoding="utf-8")
    (tmp_path / "a.rollback.sql").write_text("select 1;\nselect 2;\ngo\nselect 3", encoding="utf-8")
    migration = MigrationsCollection(tmp_path).list()[0]
    backend = MagicMock(spec=MSSQLSQLEditorDialectBackend)
    backend.prepare_statements.side_effect = object.__new__(
        MSSQLSQLEditorDialectBackend
    ).prepare_statements
    backend.transactional_ddl = True
    backend.execute_statement.side_effect = [None, RuntimeError("failed batch")]
    migrator = Migrator("mssql_sql_editor_dialect")
    migrator._backend = backend
    with pytest.raises(RuntimeError, match="failed batch"):
        getattr(migrator, operation)([migration], {})
    assert backend.execute_statement.call_count == 2
    backend.mark.assert_not_called()
