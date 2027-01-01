"""Execute the shipped recovery interface without claiming browser qualification."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_production_memory_history_recovery_ui_runtime():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for shipped recovery UI runtime checks.')
    result = subprocess.run(
        [node, str(Path(__file__).with_name('memory_history23_runtime_checks.cjs'))],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
