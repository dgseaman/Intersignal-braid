"""Execute shipped context-review and transcript controls without browser fixtures."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_context_planning_transcript_and_inspection_runtime():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for shipped context UI runtime checks.')
    result = subprocess.run(
        [node, str(Path(__file__).with_name('context_ui23_runtime_checks.cjs'))],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
