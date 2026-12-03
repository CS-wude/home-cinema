#!/usr/bin/env python3
"""Code checks with candidate-bound evidence; never deploys or opens a browser."""
import argparse, json, os, re, subprocess, sys, hashlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(output=None):
    from scripts.artifact_files import hashes, snapshot
    from scripts.build_release import source_hashes

    before = source_hashes()
    report = {
        "format": 1,
        "mode": "local-code",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "checks": [],
        "real_services": "not_run",
        "native_devices": "not_run",
        "hidden_browser": "separate_report",
    }
    log_dir = (
        Path(output).with_suffix(".logs")
        if output
        else ROOT / "artifacts/verification-logs"
    )
    if output and Path(output).exists():
        raise ValueError("Choose a new verification report path")
    log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def check(name, command, cwd=ROOT):
        start = datetime.now(timezone.utc).isoformat()
        result = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        log = log_dir / (name + ".log")
        log.write_text(result.stdout)
        os.chmod(log, 0o600)
        summary = re.findall(
            r"(\d+) passed", re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        )
        report["checks"].append(
            {
                "name": name,
                "command": command,
                "cwd": str(cwd.relative_to(ROOT)),
                "started_at": start,
                "ended_at": datetime.now(timezone.utc).isoformat(),
                "status": "passed" if result.returncode == 0 else "failed",
                "exit_code": result.returncode,
                "passed_count": int(summary[-1]) if summary else None,
                "evidence": str(log),
                "evidence_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
            }
        )
        print(name + ": " + report["checks"][-1]["status"], flush=True)
        if result.returncode:
            raise RuntimeError(name + " failed; see verification evidence")

    try:
        check("backend", [sys.executable, "-m", "pytest", "backend/tests", "-q"])
        check("web-tests", ["npm", "test"], ROOT / "frontend")
        check("native-unit", ["npm", "test"], ROOT / "apps/mobile")
        check("web-build", ["npm", "run", "build"], ROOT / "frontend")
        check(
            "shared-client-types",
            [
                str(ROOT / "frontend/node_modules/.bin/tsc"),
                "-p",
                "packages/api-client/tsconfig.json",
            ],
        )
        check(
            "shared-client-tests",
            [
                "node",
                "--experimental-transform-types",
                "--test",
                "packages/api-client/tests/client.test.ts",
            ],
        )
        from backend.app.main import app

        if app.openapi() != json.loads((ROOT / "docs/openapi.json").read_text()):
            raise RuntimeError(
                "OpenAPI differs; regenerate and review the candidate schema"
            )
        report["checks"].append({"name": "openapi-consistency", "status": "passed"})
        web = snapshot(ROOT, "frontend/dist")
        sw = web["sw.js"].decode()
        for asset in (ROOT / "frontend/dist/assets").glob("*"):
            if asset.suffix in (".js", ".css") and "/assets/" + asset.name not in sw:
                raise RuntimeError("Offline shell missing " + asset.name)
        if "__PRECACHE_ASSETS__" in sw or 'url.pathname.startsWith("/api/")' not in sw:
            raise RuntimeError("Unsafe or incomplete offline shell")
        report["checks"].append({"name": "private-offline-shell", "status": "passed"})
        after = source_hashes()
        if before != after:
            raise RuntimeError(
                "Source changed during verification; rerun for the final candidate"
            )
        report["web_hashes"] = hashes(web)
        report["source_hashes"] = after
        report["status"] = "passed"
    except Exception as error:
        report["status"] = "failed"
        report["error"] = str(error)
        raise
    finally:
        report["ended_at"] = datetime.now(timezone.utc).isoformat()
        if output:
            Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2))
            os.chmod(output, 0o600)
    print(
        "Code checks passed; real services and native device acceptance remain separate."
    )
    return report


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        run(args.output)
    except (ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + "\n")
