"""--table: read a whole SQLite or Postgres table without writing SQL."""
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from stampcheck.cli import main

START = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
# Column names StampCheck recognises without a mapping file.
AUTO = ("ticket_id", "outcome", "closed_at", "reviewed_by", "ai_decision")


def rows(n=40):
    return [(f"T-{i}", "approved", (START + timedelta(minutes=3 * i)).isoformat(), "sam", "approve")
            for i in range(n)]


def make_db(path, columns=AUTO, data=None):
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE approvals ({', '.join(columns)})")
    con.executemany("INSERT INTO approvals VALUES (?, ?, ?, ?, ?)", data or rows())
    con.execute("CREATE TABLE staff (email)")
    con.commit()
    con.close()
    return str(path)


def test_sqlite_table_with_auto_detected_columns(tmp_path, capsys):
    db = make_db(tmp_path / "app.db")
    assert main(["check", "--source", db, "--table", "approvals", "--out", str(tmp_path / "out")]) in (0, 1)
    out = capsys.readouterr().out
    assert "(table approvals)" in out
    assert "40 rows read, 40 used" in out
    for pair in ("case_id=ticket_id", "decision=outcome", "decided_at=closed_at", "reviewer=reviewed_by",
                 "recommended=ai_decision"):
        assert pair in out


def test_mapping_file_with_table(tmp_path, capsys):
    data = [(r[0], "OK", r[2], r[3], "GO") for r in rows()]
    db = make_db(tmp_path / "app.db", ("ref", "verdict_text", "done", "who", "suggestion"), data)
    mapping = tmp_path / "mapping.yaml"
    mapping.write_text("columns:\n  case_id: ref\n  decision: verdict_text\n  decided_at: done\n  reviewer: who\n"
                       "  recommended: suggestion\nvalues:\n  decision:\n    OK: approve\n"
                       "  recommended:\n    GO: approve\n")
    assert main(["check", "--source", db, "--table", "approvals", "--mapping", str(mapping),
                 "--out", str(tmp_path / "out")]) in (0, 1)
    out = capsys.readouterr().out
    assert "40 rows read, 40 used, 0 skipped" in out
    assert "case_id=ref, decision=verdict_text, decided_at=done, reviewer=who, recommended=suggestion" in out


def test_table_and_query_together_is_an_error(tmp_path, capsys):
    db = make_db(tmp_path / "app.db")
    assert main(["check", "--source", db, "--table", "approvals", "--query", "SELECT * FROM approvals",
                 "--out", str(tmp_path / "out")]) == 2
    assert "use --table or --query, not both" in capsys.readouterr().err


def test_missing_table_lists_the_tables_that_exist(tmp_path, capsys):
    db = make_db(tmp_path / "app.db")
    assert main(["check", "--source", db, "--table", "aprovals", "--out", str(tmp_path / "out")]) == 2
    err = capsys.readouterr().err
    assert "no table named 'aprovals'" in err and "Tables: approvals, staff." in err
    assert "Traceback" not in err


def test_sqlite_default_table_missing_lists_the_tables(tmp_path, capsys):
    db = make_db(tmp_path / "app.db")  # no --table: SQLite reads the reviews table, which isn't there
    assert main(["check", "--source", db, "--out", str(tmp_path / "out")]) == 2
    assert "no table named 'reviews'" in capsys.readouterr().err


def test_table_with_a_csv_source_is_an_error(tmp_path, capsys):
    csv = tmp_path / "reviews.csv"
    csv.write_text("case_id,decision,decided_at\n1,approve,2026-10-01T09:00:00Z\n")
    assert main(["check", "--source", str(csv), "--table", "approvals", "--out", str(tmp_path / "out")]) == 2
    assert "--table works with SQLite and Postgres" in capsys.readouterr().err


# ---- Postgres, with a stand-in for psycopg


class PgError(Exception):
    def __init__(self, msg, sqlstate=None):
        super().__init__(msg)
        self.sqlstate = sqlstate


class FakePostgres:
    """Has the tables refund_reviews and audit.events. Records every SQL statement it is sent."""

    def __init__(self):
        self.sql, self.description, self.result = [], None, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def rollback(self):
        self.sql.append("ROLLBACK")

    def execute(self, sql):
        self.sql.append(sql)
        if "information_schema" in sql:
            self.result = [("audit", "events"), ("public", "refund_reviews")]
        elif sql in ('SELECT * FROM "refund_reviews"', 'SELECT * FROM "audit"."events"'):
            self.description = [SimpleNamespace(name=c) for c in AUTO]
            self.result = rows()
        else:
            raise PgError(f"relation in {sql!r} does not exist", sqlstate="42P01")

    def fetchall(self):
        return self.result


def fake_psycopg(monkeypatch):
    db = FakePostgres()
    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=lambda url: db, Error=PgError))
    return db


def test_postgres_table(tmp_path, monkeypatch, capsys):
    db = fake_psycopg(monkeypatch)
    url = "postgresql://readonly:secret@db/app"
    assert main(["check", "--source", url, "--table", "refund_reviews", "--out", str(tmp_path)]) in (0, 1)
    assert db.sql == ['SELECT * FROM "refund_reviews"']
    out = capsys.readouterr().out
    assert "postgresql://***@db/app (table refund_reviews)" in out and "40 rows read, 40 used" in out
    assert "case_id=ticket_id" in out and "decision=outcome" in out
    assert "secret" not in out


def test_postgres_schema_qualified_table(tmp_path, monkeypatch):
    db = fake_psycopg(monkeypatch)
    url = "postgresql://db/app"
    assert main(["check", "--source", url, "--table", "audit.events", "--out", str(tmp_path)]) in (0, 1)
    assert db.sql == ['SELECT * FROM "audit"."events"']


def test_postgres_missing_table_lists_the_tables(tmp_path, monkeypatch, capsys):
    db = fake_psycopg(monkeypatch)
    assert main(["check", "--source", "postgresql://db/app", "--table", "reviews", "--out", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "no table named 'reviews' in the database. Tables: audit.events, refund_reviews." in err
    assert "Traceback" not in err
    assert db.sql[1] == "ROLLBACK"  # the failed SELECT aborted the transaction


def test_postgres_needs_table_or_query(tmp_path, monkeypatch, capsys):
    fake_psycopg(monkeypatch)
    assert main(["check", "--source", "postgresql://db/app", "--out", str(tmp_path)]) == 2
    assert "Postgres sources need --table <name>" in capsys.readouterr().err
