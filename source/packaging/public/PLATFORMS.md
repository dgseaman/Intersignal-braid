# Braid 2.6 Preview — platform boundaries

The delivered artifact manifest states which exact native binaries and installers
were built, tested and uploaded. Build recipes do not qualify a target platform.

- Mac: Apple silicon, macOS 13+, bundled stock Python 3.12 and libraries. Distinct
  preview app, DMG drag-to-Applications and component PKG. Ad-hoc signed and not
  notarized unless the delivery explicitly records Developer ID/notarization.
- Windows: native x64 application and Inno Setup EXE require a Windows x64 build
  host and actual native smoke tests. No host Python is needed in the resulting
  self-contained app. Python-launcher archives are a separate historical route.
- Linux: native amd64 or arm64 application and DEB require a matching Linux build
  host and smoke tests. Build on the oldest supported glibc baseline intended for
  distribution; compatibility with older systems is not inferred.

All preview defaults are separate from the stable app's profiles. Back up the
complete identity-bearing profile before explicitly testing an older marked
profile. Do not run old and new builds against the same live data.

Physical camera/Bluetooth, production WAN, named vendor MCP clients, real model
combinations, Intel Mac, and untested target operating systems remain outside
this development preview's qualification unless its report says otherwise.
