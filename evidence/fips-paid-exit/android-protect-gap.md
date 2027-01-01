# Android socket-protection evidence gap

Source inspected: phone-exit implementation based on `6fa0bc04`; the subsequent
host integration commits do not change this production path.

## Observed contract

- `FipsVpnService.kt:218` calls Android `protect(fd)` and returns its Boolean.
- `shim/src/jni_api.rs:18-49` builds a callback returning unit. A false result
  logs `VpnService.protect returned false`; Java invocation/attachment failures
  also log, but cannot return failure to the socket caller.
- `shim/src/forward.rs:221-225` invokes this callback and returns unit.

Consequently a host test asserting callback invocation does not prove that
Android protection succeeded, nor that forwarding stops on protection failure.
The current APK offers no positive, flow-correlated success evidence through this
hook. Absence of warnings is not a successful-protection measurement.

## Proposed acceptance seam (not implemented)

Introduce a result-bearing protection interface with an explicit failure reason,
retaining an adapter for legacy callers. For phone-exit flows require success
before connect/send; failure must close the socket. Keep destination and peer
identities out of public diagnostics. Expose bounded per-session counters for
attempts, successful protection, and failures, plus a session generation so
restart cannot reuse prior evidence. Verify counters at both Android/JNI and
forwarder boundaries; a host success callback remains a different evidence tier.

Required tests: false return, Java exception, absent callback and attach failure
must not permit phone-exit egress; a successful callback must permit the existing
TCP/UDP positive controls. On-device evidence must pair a fresh successful
protection event with an independently observed nonce at the endpoint and buyer.

This proposal does not claim that protection failure currently leaks traffic:
the app's own UID exclusion is a separate routing invariant. It records that
success and fail-closed enforcement cannot be established from the current
callback type. Production behavior has not been changed by this investigation.
