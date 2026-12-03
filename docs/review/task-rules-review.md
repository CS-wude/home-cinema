## R06 review — changes requested

- P2 · backend/app/engines/handler.py:42 and backend/app/engines/arr.py:159. If one household member uses the configured default A and another member selects explicit B, the owned record switches to B. Cancelling the B subscription leaves the A member active, but the handler supplies no explicit profile, reconciliation declares success, and subsequent searches continue under B. Resolve the configured fallback for active default-only households on platform-owned records. Cover that transition with an existing owned record and preserve manual ownership behavior.
- P2 · backend/app/engines/handler.py:36. Scope and accepted profile come from separate SQLite snapshots. If cancellation commits between the reads, the task can operate on the cancelled scope with a different profile and issue an upstream search. Read the combined desired state in one transaction and test an interleaved cancellation.
- P2 · backend/app/sources/__init__.py:97. Torznab attributes are reduced to a dictionary keyed by name. Two explicit language attributes on one release collapse into the last language, so a bilingual release is rejected by a rule requiring both. Collect repeated language and subtitle values before predicate evaluation and verify with a multi-attribute XML fixture.

Static source review. No live services or browser used.

## Round 1 re-review — approved

All three findings closed. Scope and accepted profiles now derive from the same fetched rows. Both Arr reconciliation and update logic apply a configured fallback on owned records, and Torznab releases retain repeated audio and subtitle attributes. Independently reran the eight tests in backend/tests/test_rules.py, all passed. No new P1/P2 finding in the reviewed changes.
