"""Exercise the part-model editor's actual add/edit interaction handlers."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for UI interaction tests')
def test_part_model_controls():
    result = subprocess.run([shutil.which('node'), '--test', str(Path(__file__).with_name('partmodels_ui.test.cjs'))],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
