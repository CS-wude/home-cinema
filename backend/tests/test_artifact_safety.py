import subprocess

import pytest
from scripts import build_release as release


def test_source_links_rejected(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    secret = tmp_path / "sentinel"
    secret.write_text("private")
    (root / "notes.txt").symlink_to(secret)
    monkeypatch.setattr(release, "ROOT", root)
    for tracked in (False, True):
        if tracked:
            subprocess.run(["git", "add", "notes.txt"], cwd=root, check=True)
        with pytest.raises(ValueError):
            release.source_hashes()


@pytest.mark.parametrize("mutation", ["replace", "remove", "extra", "link", "ancestor"])
def test_changed_verified_web_rejected(tmp_path, monkeypatch, mutation):
    import json
    from scripts.artifact_files import hashes, snapshot

    repo = tmp_path / "repo"
    dist = repo / "frontend/dist"
    dist.mkdir(parents=True)
    for name in ("index.html", "sw.js", "script.js"):
        (dist / name).write_text(name)
    report = tmp_path / "verified.json"
    report.write_text(
        json.dumps(
            {
                "status": "passed",
                "source_hashes": {},
                "web_hashes": hashes(snapshot(repo, "frontend/dist")),
            }
        )
    )
    if mutation == "replace":
        (dist / "index.html").write_text("older")
    elif mutation == "remove":
        (dist / "sw.js").unlink()
    elif mutation == "extra":
        (dist / "extra.js").touch()
    elif mutation == "link":
        (dist / "extra.js").symlink_to(report)
    else:
        moved = tmp_path / "outside"
        dist.rename(moved)
        dist.symlink_to(moved)
    monkeypatch.setattr(release, "ROOT", repo)
    monkeypatch.setattr(release, "source_files", lambda: [])
    with pytest.raises(ValueError):
        release.build_release(tmp_path / "release", verification=report)
    assert not list((tmp_path / "release").glob("*.zip"))


@pytest.mark.parametrize(
    "variant",
    ["valid", "stale", "missing", "modified", "duplicate", "wrong_target", "not_run"],
)
def test_native_reports(tmp_path, monkeypatch, variant):
    import zipfile
    from scripts.artifact_files import hashes, native_products, NATIVE_PRODUCTS

    monkeypatch.setattr(release, "ROOT", tmp_path)
    candidate = {"apps/mobile/App.js": "test"}
    reports = []
    for platform, (target, directory, _) in NATIVE_PRODUCTS.items():
        path = (
            tmp_path
            / directory
            / ("product.apk" if platform == "android" else "Demo.app/Info.plist")
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"product")
        products = hashes(native_products(tmp_path, platform))
        reports.append(
            {
                "platform": platform,
                "target": target,
                "status": "passed",
                "source_hashes": candidate,
                "artifacts": [
                    {"path": name, "sha256": value} for name, value in products.items()
                ],
            }
        )
    if variant == "stale":
        reports[-1]["source_hashes"] = {}
    elif variant == "missing":
        path.unlink()
    elif variant == "modified":
        path.write_bytes(b"modified")
    elif variant == "duplicate":
        reports.append(reports[0])
    elif variant == "wrong_target":
        reports[-1]["target"] = "device"
    elif variant == "not_run":
        reports[-1]["status"] = "not_run"
    if variant in ("valid", "not_run"):
        release.package_native(tmp_path, reports, candidate)
        with zipfile.ZipFile(tmp_path / "android-debug.zip") as archive:
            assert archive.read("product.apk") == b"product"
        if variant == "valid":
            with zipfile.ZipFile(tmp_path / "ios-simulator.zip") as archive:
                assert archive.read("Demo.app/Info.plist") == b"product"
        else:
            assert not (tmp_path / "ios-simulator.zip").exists()
    else:
        with pytest.raises(ValueError):
            release.package_native(tmp_path, reports, candidate)
