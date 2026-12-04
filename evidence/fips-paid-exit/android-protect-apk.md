# Updated protection-result APK verification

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
