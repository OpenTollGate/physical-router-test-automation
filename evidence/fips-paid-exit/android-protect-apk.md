# Updated protection-result APK verification

## Latest missing-callback fix

Source `b22da23`: all three native ABIs rebuilt, assembleDebug succeeded,
installed with `adb install -r` after verifying no demo VPN service running.
Installed SHA-256 verified by pulling the APK:
`2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`.
PRTA selection `installed or without_reset`, with PHONE_EXIT_ALLOW_CONNECT=1
and expected hash set: **5 passed, 5 deselected, 1 marker warning**, 38.19s.
This includes foreground VPN start/graceful stop, not forwarded buyer traffic.
No reset/uninstall performed. Prior build evidence below remains historical.

Source: phone-exit draft PR #2 at `9f6d2ba`.
All three native ABIs rebuilt with NDK 26.1.10909125:
x86_64, arm64-v8a, armeabi-v7a. Gradle assembleDebug succeeded.
Gradle testDebugUnitTest was UP-TO-DATE, not a fresh test execution.

APK SHA-256:
`30892d4b00fcb8e508adb9adc6b6d3e2bf3548238deffd5040ddd643befb32ce`

Verified no demo service was running before adb install -r. Update succeeded
without clearing data. Emulator: emulator-5554, Android 14 x86_64.
PRTA read-only selection with PHONE_EXIT_EXPECTED_APK_SHA256 set to the above:
4 passed, 5 deselected, 1 pre-existing flaky-marker warning, 22.15 seconds.
The provenance test pulls the installed APK and hashes its actual bytes.

The global PRTA preflight incorrectly reported adb unavailable because it was
absent from PATH; the selected tests independently located the SDK adb executable
and executed on the explicitly named emulator. This is not a router-lane run.

Includes JNI Boolean protection-result propagation and forwarding refusal when
protection reports failure. Host UDP non-egress test was verified separately:
with enforcement bypassed it failed after receiving 15 bytes; restored it passed.

Not established here: mesh buyer traffic through this APK, actual Android
protection success, Java exception injection, physical ARM execution, or lifecycle
and battery behaviour. The unchanged versionCode 43 is not provenance; use hash.
