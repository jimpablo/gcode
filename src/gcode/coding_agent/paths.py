"""Where gcode keeps its own files."""

import os
from pathlib import Path


def gcode_home() -> Path:
    """The folder ~/.gcode, unless GCODE_HOME names another one."""
    return Path(os.environ.get("GCODE_HOME") or Path.home() / ".gcode")
