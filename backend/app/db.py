"""Transactional, checksum-protected SQLite migrations. No implicit script commits."""

import os
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(path, timeout=10)
    os.chmod(path, 0o600)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def migrate_database(path: Path, *, migrations: Path = MIGRATIONS) -> int:
    steps = sorted(migrations.glob("*.sql"))
    versions = [int(p.name.split("_")[0]) for p in steps]
    if len(versions) != len(set(versions)) or versions != list(
        range(1, len(versions) + 1)
    ):
        raise RuntimeError("Migration sequence is not contiguous")
    with closing(connect(path)) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)"
        )
        con.commit()
        con.execute("BEGIN IMMEDIATE")
        try:
            applied = {
                row["version"]: row["checksum"]
                for row in con.execute("SELECT * FROM schema_migrations")
            }
            if set(applied) - set(versions):
                raise RuntimeError("Database schema is newer than this application")
            for version, step in zip(versions, steps):
                text = step.read_text()
                checksum = hashlib.sha256(text.encode()).hexdigest()
                if version in applied:
                    if applied[version] != checksum:
                        raise RuntimeError("Applied migration changed")
                    continue
                statement = ""
                for char in text:
                    statement += char
                    if char == ";" and sqlite3.complete_statement(statement):
                        con.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete migration SQL")
                con.execute(
                    "INSERT INTO schema_migrations VALUES(?,?)", (version, checksum)
                )
            con.commit()
        except BaseException:
            con.rollback()
            raise
    return versions[-1] if versions else 0
