# Third-Party Software Notices

The Braid Client source code is released by Intersignal LLC under the MIT License. That license applies to Braid code and does not relicense third-party packages installed alongside it.

## Core dependencies

- **NumPy** — BSD 3-Clause License plus upstream notices.
- **cryptography** — Apache License 2.0 or BSD 3-Clause License.

## Optional camera fallback

- **opencv-python-headless / OpenCV** — Apache License 2.0 plus upstream notices.

## Optional local sensing

- **bleak** — MIT License. Used only for local Bluetooth Low Energy discovery when the `sensing` or `full` extra is installed.

Source installations resolve dependencies separately through Python packaging tools. The self-contained Mac preview bundles the runtime components and upstream notices listed below. Review the exact license metadata shipped with your installation.

No reference to a third-party project, institution, protocol, or license implies sponsorship, certification, affiliation, or endorsement of Intersignal LLC or Braid.

## Archangel core installation

The core wheel also declares jsonschema; the pinned launcher dependency closure is listed in release/dependencies.txt. Each dependency and transitive dependency retains the license/notices included in its upstream wheel. Third-party dependency wheels are not embedded beside the Python launchers. The optional offline-pack builder preserves downloaded wheel bytes and their included notices; it does not relicense them. Test-only reconstructed local dependency fixtures used for QA are not distributed as upstream packages.

## Self-contained 2.0 preview runtime

The Mac preview redistributes Python and selected dependencies in its app bundle. Exact component versions and upstream license files are in Contents/Resources/BraidRelease/runtime-components.json and licenses/. NumPy includes its OpenBLAS/LAPACK and compiler-runtime notices. Python retains the PSF license and its bundled component notices. PyInstaller retains its bootloader redistribution exception; the application itself remains MIT. Windows/Linux Python launchers install dependencies separately. No model weights or inference server are redistributed in this package.

The Mac runtime includes certifi's Mozilla CA certificate store under its upstream MPL-2.0 terms. TLS verification remains enabled; an operator's explicit SSL_CERT_FILE override is preserved.
