#!/usr/bin/env python3
"""Start only the local development application; never opens a browser."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import uvicorn
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    if len(os.getenv("CINEMA_TOKEN", "")) < 24:
        raise SystemExit("Run scripts/cinema.py init and configure CINEMA_TOKEN first.")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise SystemExit("Build frontend first: cd frontend && npm ci && npm run build")
    os.chdir(ROOT)
    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=8262, workers=1)


if __name__ == "__main__":
    main()
