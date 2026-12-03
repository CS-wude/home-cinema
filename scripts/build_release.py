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
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def source_files():
    output = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
    )
    result = []
    for name in sorted(set(output.decode().split("\0")) - {""}):
        path = Path(name)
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
    return {str(path): digest(ROOT / path) for path in source_files()}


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


def build_release(output, *, verification=None, native_reports=()):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("Use a new output directory")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise ValueError("Build frontend before packaging")
    output.mkdir(parents=True, mode=0o700)
    hashes = source_hashes()
    code = (
        json.loads(Path(verification).read_text())
        if verification
        else {"status": "not_run"}
    )
    if code.get("status") == "passed" and code.get("source_hashes") != hashes:
        raise ValueError("Verification belongs to different source files")
    native = [json.loads(Path(path).read_text()) for path in native_reports]
    with zipfile.ZipFile(output / "source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in source_files():
            archive.write(ROOT / path, str(path))
    with zipfile.ZipFile(output / "web.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((ROOT / "frontend/dist").rglob("*")):
            if path.is_file():
                archive.write(path, str(path.relative_to(ROOT / "frontend/dist")))
    with zipfile.ZipFile(
        output / "native-projects.zip", "w", zipfile.ZIP_DEFLATED
    ) as archive:
        for path in source_files():
            if path.is_relative_to("apps/mobile") or path.is_relative_to(
                "packages/api-client"
            ):
                archive.write(ROOT / path, str(path))
    wheel_dir = output / "backend"
    wheel_dir.mkdir()
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("uv is required for an isolated backend wheel build")
    subprocess.run(
        [uv, "build", "--wheel", "--quiet", "--out-dir", str(wheel_dir)],
        cwd=ROOT,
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
        shutil.copyfile(verification, output / "verification.json")
    for i, path in enumerate(native_reports):
        shutil.copyfile(path, output / f"native-build-{i}.json")
    manifest = {
        "format": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": version,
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
                    "path": str(path.relative_to(output)),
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
    args = parser.parse_args()
    try:
        manifest = build_release(
            args.output,
            verification=args.verification,
            native_reports=args.native_report,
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
