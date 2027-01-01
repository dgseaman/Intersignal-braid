# Braid 2.6.1 · Engineering beta · January 1, 2027

## Linux release qualification

**PASS** — 1,148 tests passed, 3 skipped, 0 failed, 50 passing subtests.

Command: BRAID_TEST_BROWSER=/tmp/chromium python packaging/qualify26.py

Environment: CPython 3.12.16 on Linux x86-64; pytest 9.2.0, Playwright 1.62.0, Chromium 158.0.8127.0 (headless), OpenCV 5.1.0.95. The full suite finished in 355 seconds. The three skipped tests require a native macOS compiler/executable. One dependency deprecation warning came from the AnyIO pytest plugin. The qualification script's required browser checks passed without bypassing CSP.

The first environment attempt lacked OpenCV and a working Chromium binary; these were installed/replaced before the successful full rerun. No product test was suppressed to obtain the final result.

## Additional verification

- 76 focused context, memory, HTTP and Folio tests passed, including additive capsule selection, revoke/reselect and untracked-revision safety.
- 22 targeted browser and UI tests passed under Chromium with the original content security policy.
- 14 release integration tests passed.
- The built wheel installed in an isolated virtual environment and served the Braid 2.6.1 workspace on a fresh loopback profile.

Fixtures and simulated inference servers were used. The results do not establish real-model quality, GPU cancellation, physical-device interoperability, OS-keychain protection, or a security certification.

## Open gates

This is a Python engineering beta. Actual-model and LAN-fleet testing, target-native macOS/Windows/Linux builds, signing and notarization remain pending. The previous native app is not relabeled as 2.6.1. The 24-turn history ceiling still uses a conservative 12,000 UTF-8-byte cap; it is not a tokenizer-aware model context budget. Observe batch CLI and neutral-rewording controls remain planned work.
