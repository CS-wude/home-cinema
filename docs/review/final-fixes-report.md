# Final review fixes

Base f7ce0ba. Changed scripts/artifact_files.py, build_release.py, build_mobile.py, verify.py, cinema.py and backend/tests/test_artifact_safety.py and test_backup_upgrade.py.

Source and Web archives use snapshots read through no-follow file descriptors. The wheel builds from the archived source in a clean temporary directory. Direct maintenance commands initialize the checkout import path. Native reports bind products to the shared-client, native project and build helpers. Packaging checks the complete product files and records APK/app archives. Optional Hermes bundles are archived with metadata and separate manifest status. Web verification and packaging compare all generated files.

Focused command: .venv312/bin/python -m pytest -q backend/tests/{test_artifact_safety,test_backup_upgrade,test_release_manifest}.py. RED in temporary git archive f7ce0ba with new regression files copied in: 14 failed, 5 passed. GREEN in working candidate: 19 passed. Cases cover direct subprocess backup/restore, tracked/untracked links, stale/replaced/missing/extra/linked Web files, native candidate mismatch, target duplication, product changes and truthful not_run. Native products in tests are fixtures.

UV_OFFLINE=1 .venv312/bin/python scripts/build_release.py --output "$(mktemp -d)/release" --native-export artifacts/mobile-export succeeded, with native and code checks not_run for this packaging-only check. Wheel inspection with unzip -Z1 confirmed backend/migrations/017_media_availability.sql and backend/templates/env.example. git diff --check passed. Integrated verification and regenerated reports remain with the parent. No SDK builds or real services exercised.
Additional C4 fix: frontend/src/features/account/account.css wraps and left-aligns direct account action groups while preserving whole button labels. Parent observed the inaccessible 390px tab before the correction. cd frontend && npm run build passed; hidden-browser retest delegated to parent.
