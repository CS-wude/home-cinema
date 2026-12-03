# Mobile D1–D5

- D1. apps/mobile contains the checked-in Expo SDK 58.1.1 native development projects, React Native 0.88.1, React 19.3.0, SecureStore 58.0.3, expo-video 58.0.14, expo-file-system 58.0.16, expo-notifications 58.1.11 and npm lockfile. Versions checked against expo's published bundledNativeModules.json. src/session.js uses the shared CinemaClient, HTTPS origin validation, bounded request time, secure persisted device credentials and single-flight rotation. Manual host entry. No discovery service.
- D2. App.js exposes home, search, personal favorites with add/remove and title drill-down, title with season/episode request scope, requests and admin approvals, subscriptions and tracking, library and episodes, member calendar, notification inbox and preferences, settings and member management. Foreground and periodic refresh reread the member projection. Server checks every mutation. Screens use native controls.
- D3. src/Player.js opens a platform playback session, supplies its bearer to expo-video, seeks after sourceLoad, reports device sequences, offers track selection, next episode and native fullscreen. Installed SDK source confirms headers in ios/VideoAsset.swift and android/.../utils/DataSourceUtils.kt. Background play pauses. Receiver support, native HLS header propagation and real playback require devices.
- D4. src/offline.js implements account/server/device-scoped app-private storage, authenticated bounded Range transfers, resume, cancellation, 4 GiB quota, incremental SHA-256, grant revocation reconciliation, expiry and logout deletion. Files are cacheable and can be purged by the OS.
- D5. Native notification permission and device token registration are explicit opt-in. Notification taps load the authenticated inbox. Local-only scripts/build_mobile.py checks prerequisites and reports artifacts only after a successful build.

## Executed

- npm install --no-audit --no-fund installed 484 packages and generated package-lock.json.
- npm pack expo-template-bare-minimum@58.0.37 and CI=1 npx expo prebuild --no-install --template /tmp/expo-template-bare-minimum-58.0.37.tgz generated both native projects.
- npm ci --offline --no-audit --no-fund reproduced the final lockfile with 486 packages.
- npm test passed ten tests covering connection/origin, episode order, revoked sessions, concurrent refresh, offline namespace isolation/logout, quota, verified resume and corruption, child-only request navigation, notification payload isolation and player resume/track/sequence/next episode. React renderer uses mocked native module boundaries.
- CI=1 EXPO_OFFLINE=1 EXPO_NO_TELEMETRY=1 npx expo export --platform ios --platform android --output-dir /tmp/home-cinema-mobile-final produced Android and iOS Hermes bundles. Metro emitted a subpath resolution warning for @noble/hashes/crypto.js and successfully used file-based resolution.
- python3 scripts/build_mobile.py android debug returned not_run. Local Android SDK and Java 21 exist. Required Gradle 9.4.1 distribution is absent from the offline cache.
- python3 scripts/build_mobile.py ios simulator returned not_run. Active developer directory is CommandLineTools without full Xcode.
- Device playback, OS permission dialogs, physical-device push, offline playback on device, signing and installation remain unverified. No emulators, SDK installations, deployments or cloud builds.

## Mobile review round 1

- RED: changed playback mock to mirror the API's start_ticks default and expose the saved record through me/progress. npm test reproduced 0 !== 25. Active polling regression also initially failed checks >= 2 and led to correction of the verify return path.
- GREEN: npm test — 13 passed, 0 failed. The player test negotiates actual saved ticks, seeks once and verifies bounded HLS rotation retains position. Tests also exercise polling after admin downgrade, remote logout ordering/failure display, failed atomic metadata commits preserving prior records, and per-grant revocation on reconnect.
- Active 15-second polling verifies the device session, applies current policy and reconciles cached grants including individual entitlement reads. Invalid sources are detached. Native metadata uses SDK 58 File.writeSync and same-directory File.moveSync with overwrite, and explicitly handles errors before success.
- Online logout uses the token-rotating controller for unregister and revoke, and clears local state in finally. Native playback refreshes a changed bearer after a progress update, with one extra rotation on native source error. Manual retry retains playhead.
- CI=1 EXPO_OFFLINE=1 EXPO_NO_TELEMETRY=1 npx expo export --platform ios --platform android --output-dir /tmp/home-cinema-mobile-round1 passed for both Hermes bundles. No native installation, push or device playback was performed.
- python3 scripts/build_mobile.py android debug and python3 scripts/build_mobile.py ios simulator returned exit 2, not_run. Reports included prerequisite and build commands, targets, UTC times, outcomes and empty artifact/hash lists. Android lacked offline Gradle 9.4.1. iOS lacked full Xcode. Successful build steps hash artifact files with SHA-256. Verified required step fields on both not_run reports.

## Mobile review round 2

- RED: npm test with the renderer failing the first me/progress read returned 12 passed, 1 failed. The retry made just one cumulative history read, expected two.
- GREEN: npm test returned 13 passed, 0 failed. The renderer confirms no negotiation or writes after the failed read. Retry reads history again, sends 250000000 start ticks in the first negotiated session and reports 250000000 ticks on the first progress event. Track and reload controls capture the native playhead only after sourceLoad. No native device tests were run.
