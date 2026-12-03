KEY = '{"external_id":"999","kind":"movie","provider":"tmdb"}'
import pytest


def test_cleanup_previews_rechecks_and_restores_without_shared_loss(tmp_path):
    from backend.app.storage import StorageStore
    from backend.app.auth import AuthStore

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"video")
    s = StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    preview = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[KEY]
    )
    file.write_bytes(b"changed")
    with pytest.raises(ValueError):
        s.apply_cleanup(owner, preview["id"], 1, allowed_roots=[root])
    p = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[KEY]
    )
    s.apply_cleanup(owner, p["id"], 1, allowed_roots=[root])
    assert not file.exists()
    assert s.restore(owner, p["id"], allowed_roots=[root])["restored"] == 1
    assert file.read_bytes() == b"changed"


def test_cleanup_refuses_symlinks_and_outside_roots(tmp_path):
    from backend.app.storage import StorageStore
    from backend.app.auth import AuthStore

    root = tmp_path / "media"
    root.mkdir()
    outside = tmp_path / "secret"
    outside.write_text("private")
    (root / "link").symlink_to(outside)
    s = StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    with pytest.raises(ValueError):
        s.preview_cleanup(
            owner, root, [str(root / "link")], allowed_roots=[root], media_keys=[KEY]
        )
    with pytest.raises(ValueError):
        s.preview_cleanup(
            owner, root, [str(outside)], allowed_roots=[root], media_keys=[KEY]
        )


def test_cleanup_rechecks_new_shared_subscription_at_apply(tmp_path):
    from backend.app.storage import StorageStore
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import media_key

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"video")
    s = StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "12"}
    s.cache_media(key, {"title": "film"}, rating=6)
    p = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[media_key(key)]
    )
    s.request_media(owner, key, {"mode": "all_regular"})
    with pytest.raises(ValueError):
        s.apply_cleanup(owner, p["id"], 1, allowed_roots=[root])
    assert file.exists()


def test_restore_never_overwrites_racing_media_manager_file(tmp_path, monkeypatch):
    from backend.app import storage
    from backend.app.auth import AuthStore

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"original")
    s = storage.StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    p = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[KEY]
    )
    s.apply_cleanup(owner, p["id"], 1, allowed_roots=[root])
    original = storage.move_exclusive

    def race(source, target, expected):
        target.write_bytes(b"new movie")
        return original(source, target, expected)

    monkeypatch.setattr(storage, "move_exclusive", race)
    with pytest.raises(FileExistsError):
        s.restore(owner, p["id"], allowed_roots=[root])
    assert file.read_bytes() == b"new movie"
    assert (
        next((root / ".cinema-trash" / p["id"]).iterdir()).read_bytes() == b"original"
    )


@pytest.mark.parametrize("providers", [{}, {"Tvdb": "12"}])
def test_cleanup_route_requires_verified_provider_identity(
    tmp_path, monkeypatch, providers
):
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from backend.app import playback

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"video")
    monkeypatch.setenv("CINEMA_LIBRARY_ROOTS", __import__("json").dumps([str(root)]))
    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    app = create_app(settings)
    auth = AuthStore(settings.database_path)
    auth.bootstrap("owner", "strong-owner-password")

    async def item(actor, id, **kw):
        return {"Id": id, "Type": "Movie", "Path": str(file), "ProviderIds": providers}

    monkeypatch.setattr(playback, "entitled_item", item)
    session = auth.login("owner", "strong-owner-password", device_id="web")
    with TestClient(app) as c:
        result = c.post(
            "/api/v1/admin/storage/preview",
            headers={"Authorization": "Bearer " + session["access_token"]},
            json={"item_ids": ["a" * 32]},
        )
        assert result.status_code == 409 and file.exists()


def test_legacy_empty_identity_preview_is_rejected(tmp_path):
    from backend.app.storage import StorageStore
    from backend.app.auth import AuthStore

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"video")
    s = StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    p = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[KEY]
    )
    with s.transaction() as con:
        row = con.execute(
            "SELECT manifest_cipher FROM cleanup_previews WHERE id=?", (p["id"],)
        ).fetchone()
        manifest = s.decrypt(row[0])
        manifest[0]["media_keys"] = []
        con.execute(
            "UPDATE cleanup_previews SET manifest_cipher=? WHERE id=?",
            (s.encrypt(manifest), p["id"]),
        )
    with pytest.raises(ValueError):
        s.apply_cleanup(owner, p["id"], 1, allowed_roots=[root])
    assert file.exists()


def test_legacy_nonempty_untyped_identity_preview_requires_regeneration(tmp_path):
    from backend.app.storage import StorageStore
    from backend.app.auth import AuthStore

    root = tmp_path / "media"
    root.mkdir()
    file = root / "sample.mp4"
    file.write_bytes(b"video")
    s = StorageStore(tmp_path / "state" / "db")
    owner = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    p = s.preview_cleanup(
        owner, root, [str(file)], allowed_roots=[root], media_keys=[KEY]
    )
    with s.transaction() as con:
        row = con.execute(
            "SELECT manifest_cipher FROM cleanup_previews WHERE id=?", (p["id"],)
        ).fetchone()
        manifest = s.decrypt(row[0])
        manifest[0].pop("identity_version")
        con.execute(
            "UPDATE cleanup_previews SET manifest_cipher=? WHERE id=?",
            (s.encrypt(manifest), p["id"]),
        )
    with pytest.raises(ValueError):
        s.apply_cleanup(owner, p["id"], 1, allowed_roots=[root])
    assert file.exists()
