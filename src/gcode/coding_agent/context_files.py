"""Finds and reads the Context Files, where the user writes rules for the agent."""

from pathlib import Path

from pydantic import BaseModel


class ContextFile(BaseModel):
    path: Path
    text: str


def load_context_files(cwd: Path) -> list[ContextFile]:
    """Read the Context Files that apply in `cwd`. The closest one comes last."""
    # The user's own rules, in a file that several coding agents share
    files = _read_context_file(Path.home() / ".agents", ["AGENTS.md"])
    for folder in _project_folders(cwd):
        files += _read_context_file(folder, ["AGENTS.md", "CLAUDE.md"])
    return files


def _project_folders(cwd: Path) -> list[Path]:
    """List the folders from the project root down to `cwd`. Without git, only `cwd`."""
    folders = []
    for folder in [cwd, *cwd.parents]:
        folders.insert(0, folder)
        # .git is a folder, or a file in a worktree
        if (folder / ".git").exists():
            return folders
    return [cwd]


def _read_context_file(folder: Path, names: list[str]) -> list[ContextFile]:
    """Read the first of these files that `folder` has. The list has one file or none."""
    for name in names:
        path = folder / name
        # Skips a folder with that name, too
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            return [ContextFile(path=path, text=text)]
    return []
