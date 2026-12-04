# Phone-exit acceptance coverage — partial

Target: felixfelix-bot/fips-phone-exit draft PR #2, source 6fa0bc04.
Installed package observed: org.fips.android.phoneexitdemo, versionCode 43.
An installed version number alone does not establish APK hash/source provenance.

## Observed on emulator-5554

- PASS: installed demo package and distinct FileProvider authority.
- PASS: buyer field, save-pin button and enable switch visible in Settings.
- Command: `PHONE_SERIAL=emulator-5554 PATH=$HOME/android-sdk/platform-tools:$PATH .venv/bin/python -m pytest tests/phone/test_phone_exit_demo.py -k 'installed or present_without_reset' -p no:rerunfailures`
- Result: 2 passed, 5 deselected, 1 warning, 7.07 seconds. The warning is the
  repo's automatic flaky marker without the deliberately disabled retry plugin.

Five reset-dependent UI cases exist but are NOT VERIFIED. Do not opt in to
`PHONE_EXIT_ALLOW_RESET=1` on a phone whose identity matters. Disconnect the VPN
first. A dedicated disposable emulator is required for these cases.

## Required remaining acceptance tests

- Install exact APK: record sha256 and signing certificate before installation;
  verify package/version, native library loading and launch without a crash.
- Android socket protection: instrument actual `VpnService.protect` success
  for the forwarded flow. A host callback invocation is not this evidence.
- Encrypted two-node path: use isolated identities and configurations; prove
  an authenticated mesh session between buyer and phone before forwarding.
- Real buyer payload: destination receives a fresh nonce and buyer receives
  its matching reply through the phone. Record both endpoints and selected path.
- Negative controls: wrong authenticated peer and spoofed inner source cannot
  deliver that nonce. Timeout alone without a working positive control is weak.
- Disable/re-pin: an active flow stops; a new pin cannot retain old authorization.
- Restart and uplink loss: no unintended forwarding before explicit enabling;
  recovery and socket protection must be rechecked after handover.
- Physical device only: screen-off, Doze, foreground-service termination,
  Wi-Fi/cellular handover, thermal and energy measurements.

No placeholder E2E test is counted as coverage. The earlier unconditional-skip
traffic function was removed, as was an invalid assertion equating permission
absence with the updater being disabled. This document is a coverage ledger,
not evidence that the remaining cases passed.
