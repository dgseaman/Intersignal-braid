# Native preview installers

The current preview uses a distinct app name, bundle identifier, and default
profile. It can coexist with an earlier stable Braid installation. Installers
contain the Python runtime and application libraries; users do not install
Python to run these native apps. Model servers and weights remain separate.

Build each native app on its target OS and architecture. A macOS build cannot
produce a qualified Windows executable or Linux binary. The scripts below
provide Windows and Linux build recipes; their presence is not evidence that
those target artifacts have been built or tested. Consult the delivery's
measured results for the exact available artifacts and qualification scope.

## macOS: drag-to-Applications DMG and component PKG

Build on Apple silicon macOS using the existing isolated stock CPython 3.12
environment and `packaging/desktop-requirements.txt`:

```sh
python packaging/build_desktop.py --output /absolute/new/native-dist --work /absolute/new/native-build
python tests/native_preview20.py "/absolute/new/native-dist/Braid 2.6 Preview.app" /absolute/new/native-evidence
python packaging/package_native_installers.py \
  --app "/absolute/new/native-dist/Braid 2.6 Preview.app" \
  --native-evidence /absolute/new/native-evidence/native-preview-results.json \
  --output /absolute/new/native-installers
```

Use new output paths. The builder refuses to replace an existing app, and
packagers refuse to replace existing installer artifacts. The report must
identify the current version, architecture, and deterministic app fingerprint.
That fingerprint covers relative paths, file contents/modes, and internal
symlink targets. It excludes timestamps and developer paths. The packaging
step rejects changed apps, escaping/broken links, or mismatched reports.

The DMG contains the app and an Applications shortcut. Drag the app onto that
shortcut. The PKG installs the same app under `/Applications` using its distinct
preview name; it does not run the app, copy profiles, install startup services,
or overwrite the stable app's differently named bundle. The app then opens
the local workspace in the user's existing browser.

The packager preserves links with `ditto`, verifies code signatures, creates
and verifies the disk image, mounts it read-only, and compares the mounted
app's fingerprint with the qualified input. It checks that the PKG payload
contains only the preview app under Applications, expands the finished PKG,
and compares the extracted app fingerprint and code signature. Packaging does not execute
the PKG or certify an actual install/uninstall workflow. The installer report
states that distinction and records artifact hashes.

The PKG build disables copyfile metadata and filters AppleDouble input
sidecars. macOS can still synthesize folder metadata after filtering. Only
the two exact ancestor names `._Applications` and
`Applications/._Braid 2.6 Preview.app` are accepted outside the app, and their
presence is recorded. If those entries survive expansion as files, their
AppleDouble magic is checked; symlinks or executable/text substitutes are
rejected. All other outside-app paths fail validation with the exact path
reported. The complete expanded app must still match the qualified
fingerprint and pass code-signature verification.

Use `--formats pkg` or `--formats dmg` to build either installer independently;
the default `--formats both` publishes only when both selected artifacts verify.
PKG-only creation does not use the DiskImages driver or run `hdiutil`. Single
format reports/checksum files have `-pkg-` or `-dmg-` in their names, so those
independent runs can share an output folder without replacing earlier evidence.

On a build host where DiskImages device attachment is unavailable, an explicit
userspace disk-image path is available:

```sh
python packaging/package_native_installers.py \
  --app "/absolute/new/native-dist/Braid 2.6 Preview.app" \
  --native-evidence /absolute/new/native-evidence/native-preview-results.json \
  --output /absolute/new/native-installers \
  --formats both --dmg-verifier /absolute/local/7zz
```

The optional verifier is a locally installed 7-Zip build tool, not an app
dependency or a bundled executable. This path creates an HFS hybrid and
converts it into a complete compressed UDZO image, runs `hdiutil verify`,
requires the verifier's integrity test to succeed, extracts the image, and
compares the extracted app's exact fingerprint and code signature. The outer
volume's absolute Applications shortcut and every expected internal app
symlink are excluded from automatic extraction through an exact UTF-8 list.
Each expected internal link is then streamed from the image as bytes and must
exactly match its already validated contained source target. Only those
verified links are materialized before full fingerprint/signature comparison.
No general override of the extractor's dangerous-link protections is used,
and legitimate similarly named app folders are retained. An integrity-test warning or
changed extracted app prevents publication. The report identifies
`userspace_hfs_extraction`, records the verifier's SHA-256, sets extracted-app
comparison true, records the number of link targets verified, and leaves mounted-app comparison unset. It does not claim
that this build host mounted or executed the disk image.

The default app signature is ad hoc and the default PKG is unsigned. Neither
is Developer ID notarization. macOS may ask the user to approve opening an
unnotarized downloaded preview. If suitable Developer ID identities are
available, the build uses `BRAID_CODESIGN_IDENTITY`; the installer packager
accepts `--installer-sign-identity` and `--dmg-sign-identity`. Signing does not
itself mean notarization. No signing keys, accounts, or cloud service are
required by the app; this source does not bundle credentials or submit a
notarization request.


The Mac companion command uses a small Mach-O launcher compiled with Apple command line tools (`xcrun` and Clang). Its signature travels inside the executable rather than depending on shell-script file metadata. The app uses its bundled CLI runtime; no compiler is required on the user’s Mac.

## Windows x64: self-contained Setup EXE

Use a Windows x64 host, a supported normal CPython 3.12 installation, and Inno
Setup 6.3 or later. Inno Setup is a build tool, not an installed-app runtime
dependency. The wrapper creates an isolated dependency environment and new
build/output directories:

```powershell
powershell -File packaging\build_native_windows.ps1 `
  -BuildRoot C:\BraidBuilds\HorizonM2 `
  -InnoSetupCompiler "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

Equivalent individual steps are:

```powershell
py -3.12 -m venv C:\BraidBuilds\M2-env
C:\BraidBuilds\M2-env\Scripts\python.exe -m pip install -r packaging\desktop-requirements.txt
C:\BraidBuilds\M2-env\Scripts\python.exe packaging\build_desktop.py --output C:\BraidBuilds\M2-desktop --work C:\BraidBuilds\M2-freeze
C:\BraidBuilds\M2-env\Scripts\python.exe packaging\package_target_native.py `
  --app-dir "C:\BraidBuilds\M2-desktop\Braid 2.6 Preview" `
  --output C:\BraidBuilds\M2-installers `
  --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

The Setup EXE installs the bundled native app per user under
`%LOCALAPPDATA%\Programs\Intersignal\Braid 2.6 Preview`, creates a Start menu
entry, and offers an optional desktop shortcut. App data uses the separate
existing preview profile path under `%LOCALAPPDATA%\Intersignal`. Uninstalling
program files does not erase the user's profile. No automatic launch, startup
entry, registry permission grant, or profile migration is added.

GUI and CLI runtimes occupy separate directories; one frozen dependency
collection cannot overwrite the other. The native companion CLI is in
`BraidCLI\braid-client.exe`; `braid-client.cmd` is only a convenience wrapper
for that bundled executable. A historical Python launcher ZIP is not a native
installer and must not be labeled as one.

## Debian/Ubuntu Linux: self-contained DEB

Use a Linux amd64 or arm64 host matching the intended target architecture, a
supported CPython 3.12 build environment with venv/pip, and `dpkg-deb`. Build
on the oldest supported distribution and test the produced app on each
claimed target; bundling Python does not eliminate glibc/system-library
compatibility constraints. The wrapper can select a specific interpreter:

```sh
BRAID_BUILD_PYTHON=/absolute/path/python3.12 \
  sh packaging/build_native_linux.sh /absolute/new/braid-native-m2
```

The DEB installs the bundled runtime under
`/opt/intersignal/braid-2.6-preview` and provides a desktop application entry.
It requires ordinary system C/C++ runtime libraries and recommends `xdg-utils`
for browser launch. It does not install model weights or a cloud client.
User data remains in the separate existing preview profile under the user's
data directory. There are no package install/uninstall scripts that alter
that data. Users install through their distribution's package manager, for
example `sudo apt install ./Braid-2.6.1-Linux-amd64.deb` for a matching
Debian/Ubuntu target after checking the delivery evidence and checksum.

## Target evidence and limits

The Windows/Linux packager first checks for actual PE/ELF GUI and companion
CLI binaries, rejecting Python or shell launchers. It runs the bundled CLI's
version command and boots the native GUI with a disposable profile and a PATH
that cannot discover a host Python installation. It checks fresh-profile
state and clean shutdown before invoking Inno Setup or `dpkg-deb`.

That boot smoke does not run a real model or perform the full memory/context,
installer-execution, persistence, or uninstall qualification. The generated
report explicitly leaves `full_native_qualification` and
`installer_execution_tested` false. A Windows/Linux artifact is distributable
only with its actual target test results and remaining limitations. No target
binary is claimed merely because these scripts or unit tests exist.

Back up complete profiles, including identity files, before explicitly opening
a copied older profile with the preview. Keep the preserved baseline build and
backup for recovery. Do not run different builds against the same live profile.
