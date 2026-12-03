#!/usr/bin/env python3
"""Reproducible code checks. Does not deploy or open a browser."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run():
    subprocess.run(
        [sys.executable, "-m", "pytest", "backend/tests", "-q"], cwd=ROOT, check=True
    )
    subprocess.run(["npm", "run", "build"], cwd=ROOT / "frontend", check=True)
    subprocess.run(
        [
            str(ROOT / "frontend/node_modules/.bin/tsc"),
            "-p",
            "packages/api-client/tsconfig.json",
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        [
            "node",
            "--experimental-transform-types",
            "--test",
            "packages/api-client/tests/client.test.ts",
        ],
        cwd=ROOT,
        check=True,
    )
    from backend.app.main import app

    actual = app.openapi()
    expected = json.loads((ROOT / "docs/openapi.json").read_text())
    if actual != expected:
        raise RuntimeError(
            "OpenAPI artifact differs from the current API; regenerate and review it"
        )
    sw = (ROOT / "frontend/dist/sw.js").read_text()
    for asset in (ROOT / "frontend/dist/assets").glob("*"):
        if asset.suffix in (".js", ".css") and "/assets/" + asset.name not in sw:
            raise RuntimeError("Offline shell is missing " + asset.name)
    if "__PRECACHE_ASSETS__" in sw:
        raise RuntimeError("Offline manifest placeholder was not replaced")
    print("Code checks passed. Real-service and device acceptance are not included.")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    run()
