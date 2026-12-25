"""The read tool: shows the model what is in a file."""

from pathlib import Path

from pydantic import BaseModel, Field

from gcode.agent.types import AgentTool, ToolUpdateCallback

# One call shows no more than this
MAX_LINES = 2000
MAX_KB = 50


class ReadArguments(BaseModel):
    path: str = Field(description="Path to the file to read (relative or absolute)")
    offset: int = Field(
        default=1, ge=1, description="Line number to start reading from"
    )
    limit: int = Field(
        default=MAX_LINES, ge=1, description="Maximum number of lines to read"
    )


def create_read_tool(cwd: Path) -> AgentTool:
    """Make a read tool. Relative paths start at `cwd`."""

    async def execute(arguments: ReadArguments, _: ToolUpdateCallback) -> str:
        path = cwd / Path(arguments.path).expanduser()
        return _read_lines(path, arguments.offset, arguments.limit)

    return AgentTool(
        name="read",
        description=(
            f"Read a text file. One call shows at most {MAX_LINES} lines or {MAX_KB}KB. "
            "Use offset to read on."
        ),
        parameters=ReadArguments,
        execute=execute,
    )


def _read_lines(path: Path, offset: int, limit: int) -> str:
    """Return the wanted lines, and say where to go on when there are more."""
    with path.open(encoding="utf-8") as file:
        lines = file.readlines()
    if offset > 1 and offset > len(lines):
        raise ValueError(
            f"Offset {offset} is too high: the file has {len(lines)} lines"
        )

    shown: list[str] = []
    size = 0
    # Lines count from 1, but a list counts from 0
    for line in lines[offset - 1 :]:
        size += len(line.encode())
        if len(shown) == min(limit, MAX_LINES) or size > MAX_KB * 1024:
            break
        shown.append(line)

    notes = []
    if lines and not shown:
        # One line fills the whole limit. Show its beginning, or the model could never
        # get past it.
        beginning = lines[offset - 1].encode()[: MAX_KB * 1024]
        shown.append(beginning.decode(errors="ignore") + "\n")
        notes.append(f"Line {offset} is cut after {MAX_KB}KB.")
    last = offset - 1 + len(shown)
    if last < len(lines):
        notes.append(
            f"Showing lines {offset}-{last} of {len(lines)}. "
            f"Use offset={last + 1} to continue."
        )

    text = "".join(shown)
    if notes:
        text += f"\n[{' '.join(notes)}]"
    return text
