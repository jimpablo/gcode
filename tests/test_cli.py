"""Run the real gcode command like a user does, and check what the user sees."""

import subprocess
import sys
from pathlib import Path

# uv installs the gcode command in the same folder as python
GCODE = Path(sys.executable).parent / "gcode"


def test_help_shows_usage():
    result = subprocess.run(
        [GCODE, "--help"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert "usage: gcode" in result.stdout
