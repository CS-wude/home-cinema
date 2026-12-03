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
    content = source.read_text().replace(
        "CINEMA_TOKEN=\n", "CINEMA_TOKEN=" + secrets.token_urlsafe(32) + "\n"
    )
    with path.open("x") as output:
        os.chmod(path, 0o600)
        output.write(content)
    return "配置模板已生成；已有文件不会被覆盖。"


def backup(source, destination):
    if not source.is_file():
        raise ValueError("找不到应用数据库")
    if destination.exists():
        raise ValueError("备份目标已存在，请使用新目录")
    destination.mkdir(parents=True)
    try:
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as src:
            with sqlite3.connect(destination / "cinema.sqlite") as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("数据库完整性检查失败")
        data = destination / "cinema.sqlite"
        os.chmod(data, 0o600)
        manifest = {
            "format": 1,
            "database_sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
            "includes_secrets": False,
        }
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2))
        return "备份已通过完整性检查；服务凭据和媒体文件需单独保管。"
    except Exception:
        # Preserve partial evidence; never remove an unexpected user directory.
        raise


def restore(source, destination):
    manifest = json.loads((source / "manifest.json").read_text())
    original = source / "cinema.sqlite"
    if manifest.get("format") != 1 or hashlib.sha256(
        original.read_bytes()
    ).hexdigest() != manifest.get("database_sha256"):
        raise ValueError("备份格式或校验和错误")
    if destination.exists():
        raise ValueError("恢复目标必须是全新目录；禁止覆盖运行中的数据库")
    return backup(original, destination)


def main():
    parser = argparse.ArgumentParser(description="幕间配置与备份工具，不部署服务")
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("init")
    p.add_argument("--output", type=Path, default=PROJECT / ".env")
    p = sub.add_parser("backup")
    p.add_argument("--source", type=Path, default=PROJECT / "data/cinema.sqlite")
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("restore")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "init":
            print(setup(args.output.resolve()))
        elif args.action == "backup":
            print(backup(args.source.resolve(), args.output.resolve()))
        else:
            print(restore(args.source.resolve(), args.output.resolve()))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
