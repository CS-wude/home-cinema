import json
from backend.app.auth import AuthStore
from backend.app.personal import PersonalStore


def test_restore_revokes_sessions_and_reconciles_inflight_and_preserves_members(
    tmp_path,
):
    from scripts.cinema import backup_database, restore, validate_restore

    s = PersonalStore(tmp_path / "live" / "cinema.sqlite")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    session = a.login("owner", "strong-owner-password", device_id="phone")
    s.enqueue("pending", "test", {})
    running = s.enqueue("running", "test", {})
    s.claim_next("worker")
    backup_database(s.path, tmp_path / "backup", include_secrets=True)
    restore(tmp_path / "backup", tmp_path / "restored")
    restored = tmp_path / "restored" / "cinema.sqlite"
    assert AuthStore(restored).resolve(session["access_token"]) is None
    with s.transaction() as con:
        assert con.execute("SELECT count(*) FROM members").fetchone()[0] == 1
    from backend.app.db import connect

    with connect(restored) as con:
        assert all(
            row["needs_reconcile"]
            for row in con.execute("SELECT * FROM jobs WHERE state='retry_wait'")
        )
        assert con.execute("SELECT count(*) FROM members").fetchone()[0] == 1
    assert validate_restore(tmp_path / "backup")["valid"]
    assert (tmp_path / "restored" / "sources.key").read_bytes() == (
        s.path.parent / "sources.key"
    ).read_bytes()


def test_backup_requires_separate_key_when_excluded_and_rejects_future_schema(tmp_path):
    import pytest
    from scripts.cinema import backup_database, restore, validate_restore

    s = PersonalStore(tmp_path / "live" / "cinema.sqlite")
    a = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    s.configure(a, {"email": "a@example.test"})
    backup_database(s.path, tmp_path / "backup")
    with pytest.raises(ValueError, match="key"):
        restore(tmp_path / "backup", tmp_path / "restored")
    restore(
        tmp_path / "backup",
        tmp_path / "restored",
        key_path=s.path.parent / "sources.key",
    )
    report = json.loads((tmp_path / "backup" / "manifest.json").read_text())
    report["schema_version"] = 999
    (tmp_path / "backup" / "manifest.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="schema"):
        validate_restore(tmp_path / "backup")


def test_bad_key_restore_can_retry_same_destination(tmp_path):
    import pytest
    from cryptography.fernet import Fernet
    from scripts.cinema import backup_database, restore

    s = PersonalStore(tmp_path / "live" / "cinema.sqlite")
    a = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    s.configure(a, {"email": "a@example.test"})
    backup_database(s.path, tmp_path / "backup")
    wrong = tmp_path / "wrong.key"
    wrong.write_bytes(Fernet.generate_key())
    with pytest.raises(ValueError):
        restore(tmp_path / "backup", tmp_path / "restored", key_path=wrong)
    assert not (tmp_path / "restored").exists()
    restore(
        tmp_path / "backup",
        tmp_path / "restored",
        key_path=s.path.parent / "sources.key",
    )


def test_direct_cli_backup_restore(tmp_path):
    import os
    import sys
    import subprocess
    from scripts.cinema import PROJECT

    store = PersonalStore(tmp_path / "live/cinema.sqlite")
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    for action, source, output in [
        ("backup", store.path, tmp_path / "backup"),
        ("restore", tmp_path / "backup", tmp_path / "restore"),
    ]:
        subprocess.run(
            [
                sys.executable,
                str(PROJECT / "scripts/cinema.py"),
                action,
                "--source",
                str(source),
                "--output",
                str(output),
            ],
            check=True,
            cwd=tmp_path,
            env=env,
        )
    assert (tmp_path / "restore/cinema.sqlite").is_file()
