## R06 implementation

Migration 015 stores policy revisions, administration history and accepted snapshots. The family workflow checks conflicting explicit household profile IDs transactionally and permits a new request after cancellation. API approval checks profile availability. Arr reconciliation preserves manual records and applies the accepted profile on owned records. Source filtering uses structured metadata before pagination and includes the policy digest in candidate IDs. The admin panel maintains policies and Inquiry submits the selected policy.

## Verification

Initial RED: `PYTHONPATH=backend .venv312/bin/python -m pytest backend/tests/test_rules.py -q` stopped at collection with ModuleNotFoundError for app.rules. After adding the predicate, the four parameterized missing-field cases passed. Tests now use the repository's backend.app import convention.

Final GREEN: `.venv312/bin/python -m pytest backend/tests/test_rules.py backend/tests/test_engines.py backend/tests/test_sources.py backend/tests/test_migrations.py backend/tests/test_subscriptions.py -q` returned 44 passed, 1 Starlette deprecation warning. Coverage includes snapshot revision, failed conflicting approval, resubscription, manual library preservation and unknown candidate metadata. `cd frontend && ./node_modules/.bin/tsc --noEmit` returned exit 0.

Root integration owns mounting, schema regeneration and transfer submission invoking validate_candidate_policy before saving a new intent. No live services or deployment verified.

## Review fixes

The handler reads scopes and explicit profiles from the same SELECT. A configured default is reconciled on active owned records after the last explicit profile is cancelled. Repeated Torznab language and subtitle attributes are retained.

RED: `.venv312/bin/python -m pytest backend/tests/test_rules.py -k repeated -q` produced 1 failed, 6 deselected before the XML fix. The cancellation and owned-record fallback regression was added after implementation. GREEN: `.venv312/bin/python -m pytest backend/tests/test_rules.py backend/tests/test_engines.py backend/tests/test_subscriptions.py backend/tests/test_sources.py -q` produced 42 passed, 1 Starlette deprecation warning.
