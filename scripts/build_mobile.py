"""Build with installed native tooling and cached dependencies, entirely locally."""

import hashlib
from datetime import datetime, timezone
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MOBILE = Path(__file__).resolve().parents[1] / "apps" / "mobile"


def digest_stream(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def build_mobile(platform: str, target: str) -> dict:
    now = lambda: datetime.now(timezone.utc).isoformat()
    start = now()
    report = {
        "platform": platform,
        "target": target,
        "started_at": start,
        "steps": [],
        "artifacts": [],
    }

    def finish(status, reason=None):
        end = now()
        report.update(status=status, ended_at=end)
        if reason:
            report["reason"] = reason
            report["steps"].append(
                {
                    "name": "prerequisites",
                    "command": probe,
                    "started_at": start,
                    "ended_at": end,
                    "status": "failed",
                    "reason": reason,
                }
            )
            report["steps"].append(
                {
                    "name": "build",
                    "command": command,
                    "started_at": end,
                    "ended_at": end,
                    "status": "not_run",
                    "reason": reason,
                }
            )
        for step in report["steps"]:
            step["target"] = f"{platform}-{target}"
            step["artifact_paths"] = [a["path"] for a in step.get("artifacts", [])]
            step["evidence_hashes"] = {
                a["path"]: a["sha256"] for a in step.get("artifacts", [])
            }
        return report

    if platform == "android" and target == "debug":
        work = MOBILE / "android"
        default_sdk = (
            Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
            / "Android/Sdk"
            if os.name == "nt"
            else Path.home()
            / ("Library/Android/sdk" if sys.platform == "darwin" else "Android/Sdk")
        )
        sdk = Path(os.getenv("ANDROID_HOME", str(default_sdk)))
        properties = (work / "gradle/wrapper/gradle-wrapper.properties").read_text()
        distribution = re.search(r"(gradle-[\d.]+-bin)\.zip", properties)[1]
        cache = Path(os.getenv("GRADLE_USER_HOME", str(Path.home() / ".gradle")))
        command = [
            *(
                [os.getenv("COMSPEC", "cmd.exe"), "/c", "gradlew.bat"]
                if os.name == "nt"
                else ["./gradlew"]
            ),
            "--offline",
            "-Pandroid.builder.sdkDownload=false",
            ":app:assembleDebug",
        ]
        probe = [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; sys.exit(0 if Path(sys.argv[1]).is_dir() and any(Path(sys.argv[2]).glob('*/*.zip.ok')) else 1)",
            str(sdk),
            str(cache / "wrapper/dists" / distribution),
        ]
        if subprocess.run(probe).returncode:
            return finish(
                "not_run",
                f"Android SDK or offline {distribution} distribution unavailable",
            )
        development_key = work / "app/debug.keystore"
        if not development_key.exists():
            keytool = shutil.which("keytool")
            if not keytool:
                return finish(
                    "not_run", "keytool unavailable for local development signing"
                )
            key_command = [
                keytool,
                "-genkeypair",
                "-keystore",
                str(development_key),
                "-storepass",
                "android",
                "-alias",
                "androiddebugkey",
                "-keypass",
                "android",
                "-dname",
                "CN=Android Debug,O=Android,C=US",
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-validity",
                "10000",
            ]
            key_start = now()
            key_result = subprocess.run(key_command, capture_output=True)
            report["steps"].append(
                {
                    "name": "development-key",
                    "command": key_command,
                    "started_at": key_start,
                    "ended_at": now(),
                    "status": "passed" if key_result.returncode == 0 else "failed",
                    "exit_code": key_result.returncode,
                }
            )
            if key_result.returncode:
                return finish("failed", "Local development key generation failed")
        artifacts = work / "app/build/outputs/apk/debug"
        pattern = "*.apk"
    elif platform == "ios" and target == "simulator":
        work = MOBILE / "ios"
        command = [
            "xcodebuild",
            "-workspace",
            "app.xcworkspace",
            "-scheme",
            "app",
            "-configuration",
            "Debug",
            "-sdk",
            "iphonesimulator",
            "-destination",
            "generic/platform=iOS Simulator",
            "-derivedDataPath",
            "build",
            "CODE_SIGNING_ALLOWED=NO",
            "build",
        ]
        probe = ["xcodebuild", "-version"]
        if (
            not shutil.which("xcodebuild")
            or subprocess.run(
                ["xcodebuild", "-version"], capture_output=True
            ).returncode
        ):
            return finish("not_run", "Full Xcode unavailable")
        if not (work / "app.xcworkspace").exists():
            return finish("not_run", "Local CocoaPods workspace unavailable")
        artifacts = work / "build/Build/Products/Debug-iphonesimulator"
        pattern = "*.app"
    else:
        raise ValueError("Use android debug or ios simulator")
    build_start = now()
    report["steps"].append(
        {
            "name": "prerequisites",
            "command": probe,
            "started_at": start,
            "ended_at": build_start,
            "status": "passed",
        }
    )
    result = subprocess.run(
        command,
        cwd=work,
        env={**os.environ, "EXPO_OFFLINE": "1", "EXPO_NO_TELEMETRY": "1"},
        capture_output=True,
    )
    log_path = work / "build/cinema-build.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_bytes(result.stdout + result.stderr)
    report["build_log"] = {
        "path": str(log_path),
        "sha256": hashlib.sha256(log_path.read_bytes()).hexdigest(),
    }
    files = list(artifacts.glob(pattern)) if result.returncode == 0 else []
    for artifact in files:
        for file in sorted(artifact.rglob("*")) if artifact.is_dir() else [artifact]:
            if file.is_file():
                with file.open("rb") as stream:
                    report["artifacts"].append(
                        {"path": str(file), "sha256": digest_stream(stream)}
                    )
    status = "passed" if report["artifacts"] else "failed"
    report["steps"].append(
        {
            "name": "build",
            "command": command,
            "started_at": build_start,
            "ended_at": now(),
            "status": status,
            "exit_code": result.returncode,
            "artifacts": report["artifacts"],
        }
    )
    return finish(status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=["ios", "android"])
    parser.add_argument("target", choices=["debug", "simulator"])
    args = parser.parse_args()
    report = build_mobile(args.platform, args.target)
    print(json.dumps(report))
    raise SystemExit(0 if report["status"] == "passed" else 2)
