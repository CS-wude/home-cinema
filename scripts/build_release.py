#!/usr/bin/env python3
"""Create a private local release with source hashes and explicit verification gaps."""
import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import zipfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from scripts.artifact_files import NATIVE_PRODUCTS, native_products
from scripts.artifact_files import hashes as file_hashes, read_file, snapshot


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def source_files():
    args = ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    if (ROOT / ".git").exists():
        output = subprocess.check_output(["git", *args], cwd=ROOT)
    else:
        with tempfile.TemporaryDirectory() as index:
            subprocess.run(["git", "init", "--bare", "-q", index], check=True)
            output = subprocess.check_output(
                ["git", "--git-dir", index, "--work-tree", str(ROOT), *args], cwd=ROOT
            )
    result = []
    for name in sorted(set(output.decode().split("\0")) - {""}):
        path = Path(name)
        if (ROOT / path).resolve() != ROOT / path:
            raise ValueError(f"Unsafe source path {path}")
        if not (ROOT / path).is_file() or path.is_absolute() or ".." in path.parts:
            continue
        if any(
            part
            in {
                ".git",
                ".env",
                "data",
                "backups",
                "recovered",
                "artifacts",
                "node_modules",
                ".venv",
                ".venv312",
                "__pycache__",
                ".superpowers",
            }
            for part in path.parts
        ):
            continue
        if path.name.startswith(".env") and path.name != ".env.example":
            continue
        if path.suffix.lower() in {
            ".sqlite",
            ".key",
            ".pem",
            ".p12",
            ".p8",
            ".mobileprovision",
            ".jks",
            ".keystore",
        }:
            continue
        if path.name in {
            "local.properties",
            "google-services.json",
            "GoogleService-Info.plist",
        }:
            continue
        result.append(path)
    return result


def source_hashes():
    return file_hashes(
        {path.as_posix(): read_file(ROOT, path) for path in source_files()}
    )


def native_candidate(hashes):
    return {
        name: value
        for name, value in hashes.items()
        if name.startswith(
            (
                "apps/mobile/",
                "packages/api-client/",
                "scripts/build_mobile.",
                "scripts/build_release.",
                "scripts/artifact_files.",
            )
        )
    }


def package_native(output, reports, candidate):
    seen = set()
    for row in reports:
        platform = row["platform"]
        if platform in seen or platform not in NATIVE_PRODUCTS:
            raise ValueError("Duplicate or unknown native platform")
        seen.add(platform)
        target, relative, _ = NATIVE_PRODUCTS[platform]
        if row.get("target") != target or row.get("status") not in (
            "not_run",
            "passed",
            "failed",
        ):
            raise ValueError("Invalid native build target or status")
        if row["status"] != "passed":
            continue
        products = native_products(ROOT, platform)
        expected = file_hashes(products)
        records = row.get("artifacts", [])
        if (
            row.get("source_hashes") != candidate
            or not expected
            or len(records) != len(expected)
            or {r["path"]: r["sha256"] for r in records} != expected
        ):
            raise ValueError("Native report differs from candidate or products")
        with zipfile.ZipFile(
            output / f"{platform}-{target}.zip", "w", zipfile.ZIP_DEFLATED
        ) as archive:
            for name, data in products.items():
                info = zipfile.ZipInfo(Path(name).relative_to(relative).as_posix())
                info.external_attr = ((ROOT / name).stat().st_mode & 0xFFFF) << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)


def package_export(output, directory):
    relative = Path(directory).absolute().relative_to(ROOT)
    if not relative.is_relative_to("artifacts"):
        raise ValueError("Expected export in artifacts directory")
    exported = snapshot(ROOT, relative)
    metadata = json.loads(exported["metadata.json"])
    selected = {"metadata.json"}
    for platform in NATIVE_PRODUCTS:
        name = metadata["fileMetadata"][platform]["bundle"]
        if (
            not name.startswith(f"_expo/static/js/{platform}/")
            or not name.endswith(".hbc")
            or not exported.get(name, b"").startswith(bytes.fromhex("c61fbc03c103191f"))
        ):
            raise ValueError("Missing Hermes export bundle")
        selected.add(name)
    with zipfile.ZipFile(
        output / "native-export.zip", "w", zipfile.ZIP_DEFLATED
    ) as archive:
        for name in sorted(selected):
            archive.writestr(name, exported[name])


def summarize_verification(code, native):
    builds = {row["platform"]: row.get("status", "not_run") for row in native}
    for platform in ("android", "ios"):
        builds.setdefault(platform, "not_run")
    checks = code.get("status", "not_run")
    return {
        "code_checks": checks,
        "native_builds": builds,
        "all_code_passed": checks == "passed"
        and all(v == "passed" for v in builds.values()),
        "real_services_verified": False,
        "device_decode_verified": False,
    }


def write_source(archive, name, data):
    info = zipfile.ZipInfo(name)
    info.external_attr = (ROOT / name).lstat().st_mode << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)


def licenses():
    result = {}
    for rel in ("frontend/package-lock.json", "apps/mobile/package-lock.json"):
        lock = json.loads((ROOT / rel).read_text())
        result[rel] = [
            {
                "package": name,
                "version": value.get("version"),
                "license": value.get("license", "review_required"),
            }
            for name, value in lock.get("packages", {}).items()
            if name
        ]
    result["python"] = [
        {
            "package": d.metadata["Name"],
            "version": d.version,
            "license": d.metadata.get("License-Expression")
            or d.metadata.get("License")
            or "review_required",
        }
        for d in importlib.metadata.distributions()
    ]
    return result


def build_release(output, *, verification=None, native_reports=(), native_export=None):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("Use a new output directory")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise ValueError("Build frontend before packaging")
    output.mkdir(parents=True, mode=0o700)
    sources = {path.as_posix(): read_file(ROOT, path) for path in source_files()}
    hashes = file_hashes(sources)
    web = snapshot(ROOT, "frontend/dist")
    code = (
        json.loads(Path(verification).read_text())
        if verification
        else {"status": "not_run"}
    )
    if code.get("status") == "passed" and code.get("source_hashes") != hashes:
        raise ValueError("Verification belongs to different source files")
    if code.get("status") == "passed" and code.get("web_hashes") != file_hashes(web):
        raise ValueError("Verified Web files differ")
    native = [json.loads(Path(path).read_text()) for path in native_reports]
    package_native(output, native, native_candidate(hashes))
    if native_export:
        package_export(output, native_export)
    with zipfile.ZipFile(output / "source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sources.items():
            write_source(archive, name, data)
    with zipfile.ZipFile(output / "web.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in web.items():
            archive.writestr(name, data)
    with zipfile.ZipFile(
        output / "native-projects.zip", "w", zipfile.ZIP_DEFLATED
    ) as archive:
        for name, data in sources.items():
            path = Path(name)
            if path.is_relative_to("apps/mobile") or path.is_relative_to(
                "packages/api-client"
            ):
                write_source(archive, name, data)
    wheel_dir = output / "backend"
    wheel_dir.mkdir()
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("uv is required for an isolated backend wheel build")
    with tempfile.TemporaryDirectory() as staging:
        with zipfile.ZipFile(output / "source.zip") as archive:
            archive.extractall(staging)
        subprocess.run(
            [uv, "build", "--wheel", "--quiet", "--out-dir", str(wheel_dir)],
            cwd=staging,
            check=True,
        )
    from backend.app.db import MIGRATIONS

    version = len(list(MIGRATIONS.glob("*.sql")))
    for wheel in wheel_dir.glob("*.whl"):
        with zipfile.ZipFile(wheel) as archive:
            if (
                len(
                    [
                        n
                        for n in archive.namelist()
                        if n.startswith("backend/migrations/") and n.endswith(".sql")
                    ]
                )
                != version
            ):
                raise ValueError("Wheel is missing database migrations")
            if any(
                Path(n).name == ".env" or n.endswith(".key") for n in archive.namelist()
            ):
                raise ValueError("Private configuration in backend wheel")
    (output / "dependency-licenses.json").write_text(
        json.dumps(licenses(), ensure_ascii=False, indent=2)
    )
    if verification:
        (output / "verification.json").write_text(json.dumps(code, indent=2))
    for i, row in enumerate(native):
        (output / f"native-build-{i}.json").write_text(json.dumps(row, indent=2))
    manifest = {
        "format": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": version,
        "javascript_export": "packaged" if native_export else "not_provided",
        "source_hashes": hashes,
        "verification": summarize_verification(code, native),
        "capability_matrix": "docs/FEATURE-MATRIX.md",
        "excluded": [
            ".env",
            "decryption/signing keys",
            "private media",
            "database",
            "offline cache",
        ],
        "artifacts": [],
    }
    for path in sorted(output.rglob("*")):
        if path.is_file():
            manifest["artifacts"].append(
                {
                    "path": path.relative_to(output).as_posix(),
                    "sha256": digest(path),
                    "byte_length": path.stat().st_size,
                }
            )
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2)
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verification", type=Path)
    parser.add_argument("--native-report", type=Path, action="append", default=[])
    parser.add_argument("--native-export", type=Path)
    args = parser.parse_args()
    try:
        manifest = build_release(
            args.output,
            verification=args.verification,
            native_reports=args.native_report,
            native_export=args.native_export,
        )
        print(
            json.dumps(
                {"output": str(args.output), "verification": manifest["verification"]},
                ensure_ascii=False,
            )
        )
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
