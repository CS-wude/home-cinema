# B3 implementation review

**Spec verdict — changes required. Code quality verdict — changes required.** Static review of the adapter submission and its worker/store interfaces. Reported tests were not rerun.

- **P1 — duplicate searches across approvals.** backend/app/engines/search.py:35 keys dispatch by approval operation. Two members approving the same movie before the file arrives produce different operation keys and identical MoviesSearch commands. Sonarr has the same overlap for missing episodes. Persist coverage for outstanding searches by engine, title and episode/movie identities. Test two approvals with no intervening import and assert a single POST for each missing item.
- **P1 — explicit retryable rejections permanently suppress submission.** backend/app/engines/search.py:39 commits the intent before the POST and preserves it on every exception. If the engine explicitly rejects a request due to rate limiting, reconciliation sees no command and returns unknown forever until retries expire. Distinguish verified pre-acceptance rejection from lost responses. Permit a later dispatch for the former and retain the journal for ambiguous writes. Test a 429 followed by a successful submission.
- **P2 — unsatisfied manual-record conflict when the request is already covered.** backend/app/engines/arr.py:113 compares an unowned record against an exact household mirror. Requesting season one of a manually monitored full series fails because season two would be switched off. On unowned records check whether the existing monitoring covers the household request, without applying a narrowing diff. Test a manual two-season series with only the first season requested.
- **P2 — permanent request errors consume uncertainty retries.** backend/app/engines/base.py:119 maps upstream validation failures such as HTTP 422 to ConnectionError. The worker repeatedly reconciles and can replay a deterministically rejected write. Preserve upstream validation and unsupported-operation categories and surface terminal failures. Keep conflict handling specific to the operation.
- **P2 — stale approval can dispatch after same-scope reactivation.** backend/app/engines/handler.py:68 binds approval by member/media/scope equality. If a member cancels and reapproves the same scope before the first queued job runs, the old approval matches the new subscription and can search again. Bind search permission to the approval that activated the current subscription revision.

Monitoring reads the current household union, future selection uses a stored boundary, and absence of a journaled command from a pruned queue does not authorize blind replay. The CLI lock covers the explicit worker process lifetime. Full roadmap B3 also requires authorized candidate execution and protocol routing, explicitly recorded as outstanding in the implementation report.

## Round 1 re-review

Static review. The implementation report records six failing regressions before the fixes and 33 passing tests afterward. Tests and services were not run during review.

| Prior finding | Verdict | Implementation evidence |
| --- | --- | --- |
| Duplicate approval searches | Addressed | Reservation compares overlapping item IDs across operations in the write transaction. |
| Explicit 429 permanently suppresses retries | Addressed | A confirmed rate-limit rejection clears its reservation before retry. |
| Superset manual record fails | Addressed | Unowned records now use a coverage check. |
| Permanent validation errors retried | Addressed | HTTP 400, 415 and 422 produce terminal failures. |
| Superseded same-scope approval searches | Addressed | Approval stores the subscription revision and dispatch rechecks it in the reservation transaction. Older payloads use cancellation and replacement evidence. |

**New P1 — an ambiguous episode can permanently block unrelated episodes added later.** At backend/app/engines/search.py:91 a single intersecting unconfirmed ID aborts the entire dispatch. Suppose the journal contains an unconfirmed search for episode 1 whose job exhausted its retries. A later season approval covering episodes 1 through 10 repeatedly fails before submitting episodes 2 through 10, even though none of those IDs was ever reserved. Preserve uncertainty for episode 1 while durably dispatching uncovered IDs and tracking the remaining overlap independently. Test a terminal unresolved peer and verify that previously unrequested IDs are submitted exactly once.

**Scoped specification and quality verdicts both require changes** for the partial-overlap case.

## Round 2 re-review

**Prior P1 addressed. Scoped specification and quality verdicts pass.** The transaction reserves only uncovered item IDs for the new command and records the ambiguous peer operation separately. Reconciliation checks the new command and the peer's own submission. A restart therefore retains both the accepted work and the outstanding uncertainty. A fully overlapping request waits on its peer without sending an empty command. No new defect identified in the reviewed change.

The implementation report records one regression failing before the fix and 34 tests passing afterward, including the SQLite scenario with a failed peer job and a single POST for the nine uncovered episodes. This re-review was static. No tests or services were run.
