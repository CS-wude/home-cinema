import sqlite3

import pytest


def test_upgrade_preserves_requests(tmp_path):
    from backend.app.db import migrate_database

    path = tmp_path / "cinema.sqlite"
    with sqlite3.connect(path) as con:
        con.execute(
            "CREATE TABLE requests(kind TEXT,external_id INTEGER,title TEXT,state TEXT,updated TEXT,PRIMARY KEY(kind,external_id))"
        )
        con.execute(
            "INSERT INTO requests VALUES('tv',12,'Existing','monitoring','2026-01-01')"
        )
    assert migrate_database(path) == 17
    assert migrate_database(path) == 17
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT * FROM requests").fetchone() == (
            "tv",
            12,
            "Existing",
            "monitoring",
            "2026-01-01",
        )
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert con.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 17


def test_failed_migration_rolls_back(tmp_path):
    from backend.app.db import migrate_database

    path = tmp_path / "cinema.sqlite"
    steps = tmp_path / "steps"
    steps.mkdir()
    (steps / "001_failure.sql").write_text(
        "CREATE TABLE example(x); INSERT INTO nonexistent VALUES(1);"
    )
    with pytest.raises(sqlite3.Error):
        migrate_database(path, migrations=steps)
    with sqlite3.connect(path) as con:
        assert (
            con.execute(
                "SELECT name FROM sqlite_master WHERE name='example'"
            ).fetchone()
            is None
        )
        assert con.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 0


def test_changed_applied_migration_rejected(tmp_path):
    from backend.app.db import migrate_database

    steps = tmp_path / "steps"
    steps.mkdir()
    step = steps / "001_example.sql"
    step.write_text("CREATE TABLE example(x);")
    path = tmp_path / "db.sqlite"
    migrate_database(path, migrations=steps)
    step.write_text("CREATE TABLE example(y);")
    with pytest.raises(RuntimeError, match="changed"):
        migrate_database(path, migrations=steps)


def test_factory_settings_isolate_databases_and_tokens(tmp_path):
    from backend.app.main import create_app
    from backend.app.config import Settings
    from fastapi.testclient import TestClient

    for name in ("first", "second"):
        token = (name + "-token-") * 5
        app = create_app(
            Settings(database_path=tmp_path / name / "db.sqlite", cinema_token=token)
        )
        with TestClient(app) as client:
            assert (
                client.get(
                    "/api/requests", headers={"Authorization": "Bearer " + token}
                ).json()
                == []
            )
            assert (
                client.get(
                    "/api/requests", headers={"Authorization": "Bearer wrong"}
                ).status_code
                == 401
            )
        assert (tmp_path / name / "db.sqlite").exists()
