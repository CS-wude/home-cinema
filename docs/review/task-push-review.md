R12 review — changes requested

- P1. backend/app/routers/push.py:42 and backend/app/routers/offline.py:107 write registrations after the device/session check in a separate transaction. An in-flight registration can commit after session revocation has already fired migration 016's delete trigger, leaving the revoked device registered. Within the registration write transaction, require the authenticated session to remain active, unexpired and bound to this user/device. Cover revocation between authentication and persistence.
- P2. backend/app/routers/offline.py:107 resets updated_at on every repeated native opt-in. backend/app/push.py:79 uses that timestamp as the lower event cutoff, silently discarding queued notifications, including scheduled retries. Preserve the initial consent timestamp across upserts as the web route already does. Test register, enqueue, register again, then dispatch.
- P2. backend/app/push.py:76 and :88 revalidate a snapshot principal. If a member's active flag or policy revision changes after the device query, FamilyStore.actor raises PermissionError, aborting the full sweep for every remaining device. Skip the affected device or reload its current principal and verify the next device still receives an eligible event.

Static review. Native runtime and real push were not exercised.

## Round 1 re-review

All three findings are resolved. Both routes validate the live session inside the registration transaction, native re-registration preserves the delivery cutoff, and member invalidation during dispatch only skips that device. Targeted mocked regressions independently passed (3 passed, 12 deselected, one dependency deprecation warning). No new P1/P2 finding in the revised paths. Native runtime and live provider delivery remain unverified.
