"""Where gcode finds its own files and the folders of a project."""

import os
from pathlib import Path


def gcode_home() -> Path:
    """The folder ~/.gcode, unless GCODE_HOME names another one."""
    return Path(os.environ.get("GCODE_HOME") or Path.home() / ".gcode")


def project_folders(cwd: Path) -> list[Path]:
    """List the folders from the project root down to `cwd`. Without git, only `cwd`."""
    folders = []
    for folder in [cwd, *cwd.parents]:
        folders.insert(0, folder)
        # .git is a folder, or a file in a worktree
        if (folder / ".git").exists():
            return folders
    return [cwd]
