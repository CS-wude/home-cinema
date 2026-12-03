# Web source management and transfers

Updated the source editor, resource search and transfer list, and passed the administrator flag from FamilyPanel. Search uses selected sources, quality policy, byte-converted GiB limits and the server page cursor. Staged imports require an explicit provider identity and aired episode coordinates for TV. The source editor omits blank replacement credentials and submits the displayed revision.

## Verification

- `cd frontend && npm test` passed 13 tests in two files, including mocked requests for credential preservation, import permissions and identity, pagination, partial failure and cancelled responses.
- `cd frontend && npm run build` passed TypeScript and Vite production compilation. Vite reported the HLS chunk exceeded 500 kB.
- No real services or browser sessions were used.

## Round 1 review fixes

Editing search filters aborts any pending search and discards its cursor. Transfer list refreshes ignore responses superseded by a newer request. Retry is displayed only when the server returns can_retry=true. The parent owns the backend eligibility field.

RED: `cd frontend && npm test -- --run tests/newwebsource.test.tsx` produced three regression failures before the implementation change.

GREEN: `cd frontend && npm test` passed all 17 tests. `cd frontend && npm run build` passed with the existing HLS bundle size warning.
