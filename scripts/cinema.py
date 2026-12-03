#!/usr/bin/env python3
"""Local maintenance. Never starts services or modifies media files."""
import argparse
import hashlib
import json
import os
import secrets
import sqlite3
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def setup(path):
    source = PROJECT / ".env.example"
    if not source.is_file():
        source = PROJECT / "backend/templates/env.example"
    content = source.read_text().replace(
        "CINEMA_TOKEN=\n", "CINEMA_TOKEN=" + secrets.token_urlsafe(32) + "\n"
    )
    with path.open("x") as output:
        os.chmod(path, 0o600)
        output.write(content)
    return "配置模板已生成；已有文件不会被覆盖。"


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def schema_info(con):
    tables = {
        r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    version = (
        con.execute(
            "SELECT COALESCE(MAX(version),0) FROM schema_migrations"
        ).fetchone()[0]
        if "schema_migrations" in tables
        else 0
    )
    return tables, version


def backup_database(source, destination, *, include_secrets=False):
    source = Path(source).resolve()
    destination = Path(destination)
    if not source.is_file():
        raise ValueError("找不到应用数据库")
    if destination.exists():
        raise ValueError("备份目标已存在，请使用新目录")
    destination.mkdir(parents=True, mode=0o700)
    data = destination / "cinema.sqlite"
    with (
        sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as src,
        sqlite3.connect(data) as dst,
    ):
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("数据库完整性检查失败")
        tables, version = schema_info(dst)
        encrypted = any(
            table in tables
            and dst.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone()
            for table in (
                "sources",
                "source_candidates",
                "notification_preferences",
                "offline_grants",
                "cleanup_previews",
                "source_transfers",
                "push_devices",
            )
        )
    os.chmod(data, 0o600)
    key = source.parent / "sources.key"
    key_hash = None
    if encrypted and not key.is_file():
        raise ValueError("Encrypted configuration key missing")
    if include_secrets and key.is_file():
        with (destination / "sources.key").open("xb") as output:
            os.chmod(output.name, 0o600)
            output.write(key.read_bytes())
        key_hash = checksum(destination / "sources.key")
    manifest = {
        "format": 2,
        "schema_version": version,
        "database_sha256": checksum(data),
        "includes_secrets": bool(include_secrets),
        "key_required": bool(encrypted),
        "key_sha256": key_hash,
        "media_included": False,
        "offline_cache_included": False,
        "confidential": True,
        "credential_boundary": "Database contains member password hashes and encrypted integration settings. Preserve sources.key separately unless explicitly included; .env and media are excluded.",
    }
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2))
    os.chmod(destination / "manifest.json", 0o600)
    return manifest


def validate_restore(path):
    path = Path(path).resolve()
    manifest = json.loads((path / "manifest.json").read_text())
    data = path / "cinema.sqlite"
    if manifest.get("format") not in (1, 2) or checksum(data) != manifest.get(
        "database_sha256"
    ):
        raise ValueError("备份格式或校验和错误")
    with sqlite3.connect(data.as_uri() + "?mode=ro", uri=True) as con:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("数据库完整性检查失败")
        tables, version = schema_info(con)
        from backend.app.db import MIGRATIONS

        steps = sorted(MIGRATIONS.glob("*.sql"))
        if version > len(steps) or manifest.get("schema_version", version) != version:
            raise ValueError("Unsupported schema version")
        if "schema_migrations" in tables:
            for recorded, expected in con.execute(
                "SELECT version,checksum FROM schema_migrations"
            ):
                if (
                    recorded < 1
                    or recorded > len(steps)
                    or checksum(steps[recorded - 1]) != expected
                ):
                    raise ValueError("Applied schema checksum mismatch")
    if (
        manifest.get("key_sha256")
        and checksum(path / "sources.key") != manifest["key_sha256"]
    ):
        raise ValueError("Backup key checksum mismatch")
    return {"valid": True, "schema_version": version, "manifest": manifest}


def backup(source, destination):
    backup_database(source, destination)
    return "备份完整性检查通过；数据库含保密数据，配置密钥、环境配置和媒体边界见清单。"


def _restore_into(source, destination, *, key_path=None):
    from datetime import datetime, timezone
    from backend.app.db import migrate_database

    source = Path(source).resolve()
    destination = Path(destination)
    report = validate_restore(source)
    manifest = report["manifest"]
    if destination.exists():
        raise ValueError("恢复目标必须是全新目录；禁止覆盖运行中的数据库")
    key = Path(key_path) if key_path else source / "sources.key"
    if manifest.get("key_required") and not key.is_file():
        raise ValueError("Encrypted settings require sources.key; provide --key")
    (
        backup_database(source / "cinema.sqlite", destination, include_secrets=False)
        if (source / "sources.key").exists() or not manifest.get("key_required")
        else None
    )
    if not destination.exists():
        destination.mkdir(parents=True, mode=0o700)
        with (
            sqlite3.connect(
                (source / "cinema.sqlite").as_uri() + "?mode=ro", uri=True
            ) as src,
            sqlite3.connect(destination / "cinema.sqlite") as dst,
        ):
            src.backup(dst)
        os.chmod(destination / "cinema.sqlite", 0o600)
    if key.is_file():
        from cryptography.fernet import Fernet

        candidate = key.read_bytes()
        cipher = Fernet(candidate)
        # Check an existing encrypted record before accepting an unrelated key.
        with sqlite3.connect(destination / "cinema.sqlite") as con:
            tables, _ = schema_info(con)
            for table, column in (
                ("sources", "config_cipher"),
                ("source_candidates", "private_cipher"),
                ("notification_preferences", "settings"),
                ("offline_grants", "upstream_cipher"),
                ("cleanup_previews", "manifest_cipher"),
                ("source_transfers", "intent_cipher"),
                ("push_devices", "token_cipher"),
            ):
                if table in tables:
                    row = con.execute(
                        "SELECT " + column + " FROM " + table + " LIMIT 1"
                    ).fetchone()
                    if row:
                        try:
                            cipher.decrypt(row[0].encode())
                        except Exception as exc:
                            raise ValueError("Incorrect restore key") from exc
        with (destination / "sources.key").open("xb") as output:
            os.chmod(output.name, 0o600)
            output.write(candidate)
    data = destination / "cinema.sqlite"
    migrate_database(data)
    with sqlite3.connect(data) as con:
        con.execute("UPDATE sessions SET revoked=1,refresh_hash=NULL")
        con.execute(
            "UPDATE playback_sessions SET revoked_at=?",
            (datetime.now(timezone.utc).isoformat(),),
        )
        con.execute("UPDATE offline_grants SET state='revoked'")
        con.execute(
            "UPDATE jobs SET state='retry_wait',needs_reconcile=1,worker_id=NULL,lease_token=NULL,lease_until=NULL,next_run_at=0 WHERE state IN ('pending','retry_wait','running','reconciling')"
        )
        con.execute(
            "UPDATE notification_deliveries SET state='uncertain' WHERE state IN ('pending','retry_wait','sending')"
        )
        con.execute("DELETE FROM push_devices")
    (destination / "restore-report.json").write_text(
        json.dumps(
            {
                "restored": True,
                "sessions_revoked": True,
                "jobs_require_reconciliation": True,
                "offline_grants_revoked": True,
                "media_included": False,
            },
            indent=2,
        )
    )
    return "恢复完成：会话与离线授权已撤销，未完成任务先核对结果；媒体和.env未恢复。"


def restore(source, destination, *, key_path=None):
    import tempfile
    import shutil
    from backend.app.file_moves import move_exclusive

    destination = Path(destination).absolute()
    validate_restore(source)
    if destination.exists():
        raise ValueError("恢复目标必须是全新目录；禁止覆盖运行中的数据库")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging_parent = Path(
        tempfile.mkdtemp(prefix=".cinema-restore-", dir=destination.parent)
    )
    try:
        staging = staging_parent / "data"
        result = _restore_into(source, staging, key_path=key_path)
        st = staging.stat()
        move_exclusive(staging, destination, [st.st_size, st.st_mtime_ns, st.st_ino])
        return result
    finally:
        shutil.rmtree(staging_parent)


def main():
    parser = argparse.ArgumentParser(description="幕间配置与备份工具，不部署服务")
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("init")
    p.add_argument("--output", type=Path, default=PROJECT / ".env")
    p = sub.add_parser("backup")
    p.add_argument("--source", type=Path, default=PROJECT / "data/cinema.sqlite")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument(
        "--include-secrets",
        action="store_true",
        help="显式包含解密密钥；备份目录必须私密保管",
    )
    p = sub.add_parser("restore")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--key", type=Path, help="原 sources.key，不会包含在默认备份中")
    args = parser.parse_args()
    try:
        if args.action == "init":
            print(setup(args.output.resolve()))
        elif args.action == "backup":
            backup_database(
                args.source.resolve(),
                args.output.resolve(),
                include_secrets=args.include_secrets,
            )
            print("备份完成，媒体与.env未包含；保密边界见 manifest.json。")
        else:
            print(
                restore(args.source.resolve(), args.output.resolve(), key_path=args.key)
            )
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(PROJECT))
    main()
