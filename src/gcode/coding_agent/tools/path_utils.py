"""How the tools understand the paths that the model gives them."""

from pathlib import Path


def resolve_to_cwd(path: str, cwd: Path) -> Path:
    """Relative paths start at `cwd`, and ~ is the user's home folder."""
    # An absolute path wins: joining it to `cwd` gives only the absolute path
    file = cwd / Path(path).expanduser()
    # A folder, or a special file. Reading a special file may never end.
    if file.exists() and not file.is_file():
        raise ValueError(f"{path} is not a regular file")
    return file
