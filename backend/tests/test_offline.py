import pytest
from dataclasses import replace


def test_offline_grants_are_bound_revocable_expiring_and_quota_limited(tmp_path):
    from backend.app.offline import OfflineStore
    from backend.app.auth import AuthStore

    s = OfflineStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    row = s.grant(
        owner,
        "a" * 32,
        "device",
        "https://media.test/Videos/" + ("a" * 32) + "/stream",
        ttl=3600,
        now=0,
    )
    assert row["state"] == "preparing" and "upstream_cipher" not in row
    assert (
        s.grant(owner, "a" * 32, "device", "private", ttl=3600, now=1)["id"]
        == row["id"]
    )
    with pytest.raises(ValueError, match="another version"):
        s.grant(
            owner,
            "a" * 32,
            "device",
            "another-url",
            ttl=3600,
            now=1,
            explicit_version=True,
        )
    with pytest.raises(PermissionError):
        s.authorize(owner, row["id"], "other", now=2)
    assert s.authorize(owner, row["id"], "device", now=2)["id"] == row["id"]
    with pytest.raises(PermissionError):
        s.authorize(owner, row["id"], "device", now=3601)
    s.revoke(owner, row["id"])
    with pytest.raises(PermissionError):
        s.authorize(owner, row["id"], "device", now=2)


def test_offline_hash_is_complete_and_resume_requires_content_range(tmp_path):
    import httpx, hashlib
    from backend.app.offline import download_file

    destination = tmp_path / "cache"
    destination.with_suffix(".part").write_bytes(b"ab")
    import json

    destination.with_suffix(".resume").write_text(
        json.dumps(
            {
                "url_hash": hashlib.sha256(b"https://media.test/file").hexdigest(),
                "validator": '"v1"',
                "total": 4,
            }
        )
    )

    def respond(request):
        assert request.headers["Range"] == "bytes=2-"
        return httpx.Response(
            206,
            headers={
                "Content-Range": "bytes 2-3/4",
                "Content-Length": "2",
                "ETag": '"v1"',
            },
            content=b"cd",
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        size, digest = download_file(
            client, "https://media.test/file", destination, max_bytes=10
        )
    assert (
        destination.read_bytes() == b"abcd"
        and size == 4
        and digest == hashlib.sha256(b"abcd").hexdigest()
    )
    destination.unlink()
    destination.with_suffix(".part").write_bytes(b"ab")
    with httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(206, content=b"cd"))
    ) as client:
        with pytest.raises(ValueError):
            download_file(client, "https://media.test/file", destination, max_bytes=10)


def test_offline_list_filters_policy_revisions(tmp_path):
    from backend.app.offline import OfflineStore
    from backend.app.auth import AuthStore

    s = OfflineStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    row = s.grant(owner, "a" * 32, "device", "private")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET policy_revision=policy_revision+1 WHERE id=?",
            (owner.user_id,),
        )
    assert not s.list_for(replace(owner, policy_revision=2))


def test_terminal_failure_releases_grant_and_allows_new_intent(tmp_path):
    import json
    from backend.app.offline import OfflineStore, OfflineHandler
    from backend.app.auth import AuthStore

    s = OfflineStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    first = s.grant(owner, "a" * 32, "device", "private")
    OfflineHandler(s).on_terminal_failure(
        {"payload": json.dumps({"grant_id": first["id"]})}
    )
    assert s.list_for(owner)[0]["state"] == "failed"
    assert s.grant(owner, "a" * 32, "device", "private")["id"] != first["id"]


def test_expiry_renewal_retains_tombstone_for_cleanup(tmp_path):
    import time
    from backend.app.offline import OfflineStore
    from backend.app.auth import AuthStore

    s = OfflineStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    old = s.grant(
        owner, "a" * 32, "device", "private", now=time.time() - 4000, ttl=3600
    )
    (s.cache / old["id"]).write_bytes(b"old cache")
    new = s.grant(owner, "a" * 32, "device", "private")
    assert new["id"] != old["id"]
    s.cleanup()
    assert not (s.cache / old["id"]).exists()


def test_maintenance_repairs_failed_job_preparing_grant(tmp_path):
    from backend.app.offline import OfflineStore
    from backend.app.auth import AuthStore

    s = OfflineStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    g = s.grant(owner, "a" * 32, "device", "private")
    with s.transaction() as con:
        con.execute(
            "UPDATE jobs SET state='failed' WHERE operation_key=?",
            ("offline:" + g["id"],),
        )
    s.cleanup()
    assert s.list_for(owner)[0]["state"] == "failed"
