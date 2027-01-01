# Braid 2.6 Preview — build inputs

Use CPython 3.10–3.13 and an isolated environment. From the delivered source
folder, install with `python -m pip install .`. Run with an explicit fresh
profile: `python -m braid_client.preview20 --profile /absolute/new/preview --port 0 --open`.
Build a wheel with `python -m build --wheel --no-isolation` after installing
build requirements. Run `python -m pytest tests folio_tests -q -rs` separately.

## Native Mac application and easy installers

Build on Apple silicon with Apple command line tools, stock CPython 3.12.13 and the pinned inputs in
`packaging/desktop-requirements.txt`. Run:

```sh
python packaging/build_desktop.py --output /absolute/new/desktop --work /absolute/new/build
python tests/native_preview20.py "/absolute/new/desktop/Braid 2.6 Preview.app" /absolute/private/evidence
python packaging/package_native_installers.py --app "/absolute/new/desktop/Braid 2.6 Preview.app" --native-evidence /absolute/private/evidence/native-preview-results.json --output /absolute/new/installers
```

The native harness must pass for the exact fingerprint packaged. Installer
packaging preserves framework links, checks code signatures, mounts and reads
back the disk image, and verifies the PKG's payload paths. It does not execute
an installer or modify a profile. Retest the delivered extracted app as well.

The app uses a separate `Braid 2.6 Preview` identity and profile. The bundle ID
is `ai.intersignal.braid26.preview`, CFBundleShortVersionString is `2.6.1`, build
number is `206003`, and runtime version is `2.6.1`. Internal module names
`preview20` and `native_preview20.py` remain for compatibility.

## Windows and Linux native packages

Run the target build and packaging scripts on those operating systems. Windows
uses a self-contained PyInstaller application plus Inno Setup. Linux uses a
self-contained application plus a DEB. Consult NATIVE_INSTALLERS.md and the
accompanying artifact manifest for exact commands and actual completed builds.
A script or a Python launcher is not a tested native binary.

Model weights and inference servers are not bundled. Do not use historical
1.x standalone scripts or the historical 2.2 package_preview/package_windows
release recipes to label a new preview. Signing and notarization require the
owner's relevant credentials; ad-hoc or unsigned status must remain explicit.

## 2.6 qualification

Install the test and optional camera/sensing dependencies with `python -m pip install ".[dev]"` and run `python -m playwright install chromium`. On a host with loopback enabled run `python packaging/qualify26.py`. The full suite and required browser tests must pass. Windows x64 (Inno Setup 6) and Linux (dpkg-deb) scripts perform this gate before freezing. Test installation and removal on clean target systems before distribution.

For Mac distribution set BRAID_CODESIGN_IDENTITY to the full Developer ID Application identity before build_desktop.py. With an existing Apple notarytool keychain profile, run `python packaging/macos/notarize26.py --app "/path/Braid 2.6 Preview.app" --profile PROFILE --output /path/Braid-2.6-notarized.zip`. This release command runs qualification, submits a copy to Apple, staples it, then verifies the extracted result. Development builds without an identity are ad-hoc only. Earlier package_preview.py distribution metadata is historical. Use its source_archive function only for this snapshot.
