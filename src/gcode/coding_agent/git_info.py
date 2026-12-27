"""Asks git which code a Run works on, and which code gcode itself is."""

import json
import subprocess
from importlib.metadata import distribution
from pathlib import Path

from pydantic import BaseModel


class GitInfo(BaseModel):
    """The state of a project."""

    # None before the first commit
    commit: str | None
    # None when no branch is checked out
    branch: str | None
    # Whether there are uncommitted changes. A new file is one too, unless the user has
    # told git to leave those out.
    dirty: bool


def read_git_info(cwd: Path) -> GitInfo | None:
    """Look at the project of `cwd`. Without a git project, or without git, get None."""
    changes = _run_git("status", "--porcelain", cwd=cwd)
    if changes is None:
        return None
    return GitInfo(
        commit=_run_git("rev-parse", "--verify", "HEAD", cwd=cwd),
        branch=_run_git("branch", "--show-current", cwd=cwd) or None,
        dirty=changes != "",
    )


def read_gcode_commit() -> str | None:
    """Return the commit of gcode itself, or None when it is not in its own checkout."""
    # Only an --editable install runs the code of a checkout. Python notes where that is.
    install = json.loads(distribution("gcode").read_text("direct_url.json") or "{}")
    if not install.get("dir_info", {}).get("editable"):
        return None
    root = Path.from_uri(install["url"])
    # Name the .git to use, or git could find the one of another project: further up, or
    # the one in GIT_DIR, which git sets for its hooks
    return _run_git(
        "--git-dir", str(root / ".git"), "rev-parse", "--verify", "HEAD", cwd=root
    )


def _run_git(*args: str, cwd: Path) -> str | None:
    """Return what git prints, or None when it fails or is not on this computer."""
    try:
        result = subprocess.run(
            # gcode only looks, so it must not get in the way of another git
            ["git", "--no-optional-locks", *args],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            # The name of a branch or a file does not have to be valid text
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None
