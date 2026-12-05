# Phone-exit demo APK acceptance

Run from the PRTA root (exclusive use of the target device is required):

```sh
PATH=/home/c08r4d0r/android-sdk/platform-tools:$PATH python -m pytest tests/phone/test_phone_exit_apk.py -v -p no:cacheprovider --capture=tee-sys --results=results/phone-exit
```

The tested interpreter was `/home/c08r4d0r/.hermes/hermes-agent/venv/bin/python`
(Python 3.11.15, pytest 9.1.1, pytest-timeout 2.4.0); no packages were installed.
`PHONE_EXIT_SERIAL` defaults to `emulator-5554`. This dedicated variable avoids
conftest's automatic PHONE_SERIAL substitution. `PHONE_EXIT_APK` defaults to
`~/.cache/fips-phone-exit-demo-v0.17.0-demo.1.apk`; its SHA256 must be
`61b4ea3a0097ac2d740d99f8b451b829e2aa6815d3f3a06c262088f50ddd7aa0`.
A mismatch prevents installation. Missing adb/device skips all six tests with reasons.
Missing APK or broken adb/UI is a failure, not a pass.

## Effects and exit criteria

Only `org.fips.android.phoneexitdemo` is installed/replaced and its data cleared.
The existing `org.fips.android` app is not touched. The lane clears logcat, dismisses
the hotspot education dialog with Not now, types a public test pin, enables and
disables the demo preference, and force-stops the demo after each completed
settings fixture. It never presses Connect, deploys to a router, or spends funds.
The module overrides the router fixture with None and reuses ADBDevice directly
because the shared multi-client adb fixture depends on router configuration.

Acceptance requires all six tests to pass: artifact identity; install/launch/focus
and no AndroidRuntime fatal in the launch observation window; fresh default OFF;
invalid buyer inline error and OFF; save disables/explicit enable/disable persists
through process restart; disabled, unchecked updater with demo-specific label.
The suite uses a 180-second per-test timeout (inherited default is 60 seconds).
Selectors are resource-ID based; scroll geometry targets the supplied 320x640 guest.

`PHONE_EXIT_ARTIFACT`, `PHONE_EXIT_UI`, and `PHONE_EXIT_PREF` lines are greppable.
PNG/XML captures and filtered preference readbacks go under the results directory.
Raw preferences are never saved (they include encrypted identity material).
An absent enabled preference on first run is reported as absent, not a stored false.
After explicit actions the key must read true/false as expected. If run-as is denied,
the log explicitly says UI_ONLY; that weaker evidence is not persistence proof.

This does NOT prove packet forwarding, paid access, peer authentication, real-phone
hotspot/radio behavior, battery/lifecycle behavior, update backend/network isolation,
or production safety. Updater evidence is the disabled widget, not a network trace.

## Measured results, 2026-12-04

Android 14 x86_64 emulator-5554, 320x640:
- Full successful run: `6 passed, 1 warning in 174.11s (0:02:54)`.
  `results/phone-exit-pytest5.log`, screenshots/XML in `results/phone-exit-run5/phone-exit/`.
  All state evidence used UI_AND_RUN_AS. Updater needed **11 scrolls**.
- Final repeat after adding the dedicated serial selector:
  `3 passed, 1 warning, 3 errors in 49.91s`.
  `results/phone-exit-final.log`: default OFF passed; invalid-buyer, persistence,
  updater setup errored because uiautomator returned `Killed`. This is a real
  rail reliability blocker, not a successful final acceptance run.
- Missing-selected-device control (`PHONE_EXIT_SERIAL=not-attached`):
  `6 skipped, 1 warning in 0.05s`; each reason:
  `phone-exit: selected device not-attached not attached/authorized; available=['emulator-5554']`.
- Warning: inherited conftest adds an unregistered `flaky` marker (rerun plugin absent).

Earlier harness failures exposed the Android 14 focus field living in `dumpsys window
 displays`, the bottom-navigation exclusion, and the asynchronously appearing hotspot
dialog. These were fixed before the successful run. A first missing-device control
using PHONE_SERIAL instead was redirected to the emulator by shared conftest and was
interrupted; do not use that variable to select this lane's target.
