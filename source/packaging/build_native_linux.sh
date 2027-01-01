#!/bin/sh
set -eu
if [ "$(uname -s)" != "Linux" ]; then
  echo "Run this native build on the target Linux architecture." >&2
  exit 2
fi
braid_source_root=$(CDPATH= cd -P "$(dirname "$0")/.." && pwd)
braid_build_root=${1:?Choose a new absolute native build directory}
case "$braid_build_root" in /*) ;; *) echo "Use an absolute build directory." >&2; exit 2 ;; esac
if [ -e "$braid_build_root" ]; then
  echo "Choose a new build directory; existing files will not be replaced." >&2
  exit 2
fi
braid_build_python=${BRAID_BUILD_PYTHON:-python3.12}
mkdir -p "$braid_build_root"
"$braid_build_python" -m venv "$braid_build_root/environment"
braid_env_python="$braid_build_root/environment/bin/python"
cd "$braid_source_root"
"$braid_env_python" -m pip install -r packaging/desktop-requirements.txt
"$braid_env_python" -m pip install pytest playwright
"$braid_env_python" -m playwright install chromium
"$braid_env_python" packaging/qualify26.py
"$braid_env_python" packaging/build_desktop.py --output "$braid_build_root/desktop" --work "$braid_build_root/freeze"
braid_application_name=$("$braid_env_python" -c 'from braid_client.release_identity import APP_NAME; print(APP_NAME)')
"$braid_env_python" packaging/package_target_native.py --app-dir "$braid_build_root/desktop/$braid_application_name" --output "$braid_build_root/installers"
