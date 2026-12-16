import pytest

from classic.migrations.backends.mssql_sql_editor_dialect import (
    BatchSyntaxError,
    split_mssql_batches as split,
)


@pytest.mark.parametrize("nl", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("go", ["go", "GO", "Go", "gO"])
def test_case_and_line_endings(nl, go):
    assert split(f"\ufeffselect 1{nl} \t{go}{nl}select 2{nl}") == [
        f"select 1{nl}", f"select 2{nl}"
    ]


def test_semicolons_and_procedure():
    sql = "create or alter procedure dbo.p\nas\nselect 1;\nselect 2;\n"
    assert split(sql + "go\nselect 3") == [sql, "select 3"]
    sql = "declare @id int = 1;\nselect @id;\n"
    assert split(sql + "go") == [sql]


@pytest.mark.parametrize("suffix", [" -- comment", "-- comment", " /* comment */",
                                     " /* a /* nested */ b */ -- x"])
def test_comments_on_go(suffix):
    assert split("select 1\ngo" + suffix + "\nselect 2") == ["select 1\n", "select 2"]
    assert split("select 1\n/* a */ go\nselect 2") == ["select 1\n", "select 2"]


def test_repeat():
    assert split("select 1\nGO 3 -- x\nselect 2") == ["select 1\n"] * 3 + ["select 2"]


@pytest.mark.parametrize("sql", [
    "select 'a''b\ngo\nc'\n",
    'select "a""b\ngo\nc"\n',
    "select [a]]b\ngo\nc]\n",
    "/* a\n/* b\ngo\n*/\ngo\n*/\nselect 1\n",
])
def test_protected(sql):
    assert split(sql + "go\nselect 2") == [sql, "select 2"]


@pytest.mark.parametrize("sql", [
    "select go from t\n", "select logo from t\n", "select 1 -- go\n",
    "select 1\n go from t\n", "select 'go', [go], \"go\"\n",
])
def test_no_inline_split(sql):
    assert split(sql) == [sql]


def test_empty():
    assert split("go\n-- x\ngo\n/* comment */\ngo\n") == []


@pytest.mark.parametrize("sql", [
    "select 1\ngo 0", "select 1\ngo -1", "select 1\ngo 10001",
    "select 1\ngo 2x", "select 1\ngo;", "select 1\ngo /* unterminated",
    "select 'unterminated", "/* unterminated",
])
def test_invalid(sql):
    with pytest.raises(BatchSyntaxError):
        split(sql)


def test_temp_table():
    assert len(split("create table #x(id int)\ngo\ninsert #x values (1)\ngo\nselect * from #x")) == 3


def test_metadata_preserved():
    sql = "-- transactional: true\n-- depends: a\n\nselect 1\n"
    assert split(sql + "go") == [sql]
