"""Asks git which code a Run works on, and which code gcode itself is."""

import subprocess
from pathlib import Path

from pydantic import BaseModel


class GitInfo(BaseModel):
    """The state of a project."""

    # None before the first commit
    commit: str | None
    # None when no branch is checked out
    branch: str | None
    # Whether there are uncommitted changes. A new file is one too.
    dirty: bool


def read_git_info(cwd: Path) -> GitInfo | None:
    """Look at the project of `cwd`. Without a git project, or without git, get None."""
    changes = _run_git("status", "--porcelain", cwd=cwd)
    if changes is None:
        return None
    return GitInfo(
        commit=_run_git("rev-parse", "HEAD", cwd=cwd),
        branch=_run_git("branch", "--show-current", cwd=cwd) or None,
        dirty=changes != "",
    )


def read_gcode_commit() -> str | None:
    """Return the commit of gcode itself, or None when it is not in its own checkout."""
    # In the checkout, the gcode package is in src
    source = Path(__file__).parents[2]
    if source.name != "src":
        return None
    root = source.parent
    # Name the .git to use. When it is not there, git would look for one further up, and
    # find the project that gcode is installed in.
    return _run_git("--git-dir", str(root / ".git"), "rev-parse", "HEAD", cwd=root)


def _run_git(*args: str, cwd: Path) -> str | None:
    """Return what git prints, or None when it fails or is not on this computer."""
    try:
        result = subprocess.run(
            # gcode only looks, so it must not get in the way of another git
            ["git", "--no-optional-locks", *args],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            # The name of a file does not have to be valid text
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None
