"""Regenerate versioned API schema and shared TypeScript types, without remote upload."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.main import app

if __name__ == "__main__":
    (ROOT / "docs/openapi.json").write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n"
    )
    subprocess.run(
        [
            str(ROOT / "frontend/node_modules/.bin/openapi-typescript"),
            str(ROOT / "docs/openapi.json"),
            "-o",
            str(ROOT / "packages/api-client/src/schema.d.ts"),
        ],
        check=True,
        cwd=ROOT,
    )
