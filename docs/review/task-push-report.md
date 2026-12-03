# R12 optional Push

Backend implementation lives in backend/app/push.py, backend/app/routers/push.py, backend/app/routers/offline.py and backend/app/notifications.py. Migration backend/migrations/016_push.sql adds encrypted browser registrations and revokes registered devices on session revocation. Delivery reuses notification_deliveries for per-device claims, terminal ambiguous sends, suppressed events and bounded rejection retries. Native and browser transports require explicit configuration and device registration.

Frontend changes are frontend/src/PushSettings.tsx, frontend/public/sw.js and the settings action in apps/mobile/App.js. Native builds require EXPO_PUBLIC_EAS_PROJECT_ID. Browser and native notifications use generic content. Config uses CINEMA_EXPO_PUSH_ENABLED and CINEMA_EXPO_ACCESS_TOKEN, or CINEMA_WEB_PUSH_ENABLED and CINEMA_VAPID_PRIVATE_KEY, CINEMA_VAPID_PUBLIC_KEY and CINEMA_VAPID_SUBJECT. Optional CINEMA_WEB_PUSH_ORIGINS is a JSON array of exact HTTPS origins.

The publisher's [pywebpush 2.5.0 release](https://pypi.org/project/pywebpush/2.5.0/) uses MPL 2.0. License text was verified in the installed distribution's licenses/LICENSE.

Initial RED command: `.venv312/bin/python -m pytest -q backend/tests/test_push.py` failed during collection with ModuleNotFoundError for backend.app.push. Before the Web registration integration test, `.venv312/bin/python -m pytest -q backend/tests/test_push.py backend/tests/test_notifications.py backend/tests/test_migrations.py backend/tests/test_offline_routes.py` returned 19 passed and one third-party deprecation warning. `cd frontend && npm run build` completed successfully with a Vite large-chunk warning. All notification delivery tests use mocks. Provider credentials, real device permissions and actual provider delivery were not exercised. Expo ticket acceptance indicates provider acceptance only.

After integration the same four-file pytest command returned 22 passed, 1 warning in 2.36s. This includes a real mounted FastAPI endpoint with synthetic subscription data, encrypted storage, cross-device denial, session revocation, child suppression, per-device idempotency, unknown-send no replay, permanent revocation, bounded 429 retry and mocked provider request tests. Test changes are backend/tests/test_push.py and backend/tests/test_migrations.py.

## Review round 1

Native and Web registration now recheck live session validity, ownership, device, active membership and current policy revision inside the same BEGIN IMMEDIATE transaction that persists the registration. Native upsert preserves initial consent time. Push sweep skips an invalidated member during preference and event-policy checks while continuing delivery to other members.

RED and GREEN used `.venv312/bin/python -m pytest -q backend/tests/test_push.py -k 'registration_after_revocation or repeated_optin or concurrent_policy_change'`. Before fixes all three failed (12 deselected, one warning, 0.63s). After fixes all three passed (12 deselected, one warning, 0.61s). Broader command `.venv312/bin/python -m pytest -q backend/tests/test_push.py backend/tests/test_offline_routes.py backend/tests/test_notifications.py backend/tests/test_migrations.py` passed 25 tests in 2.67s with one Starlette dependency deprecation warning.
