"""The read tool: shows the model what is in a file."""

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.limits import MAX_KB, MAX_LINES
from gcode.coding_agent.tools.path_utils import resolve_to_cwd
from gcode.coding_agent.types import ToolDefinition, ToolView


class ReadArguments(BaseModel):
    path: str = Field(description="Path to the file to read (relative or absolute)")
    offset: int = Field(
        default=1, ge=1, description="Line number to start reading from"
    )
    limit: int = Field(
        default=MAX_LINES, ge=1, description="Maximum number of lines to read"
    )


def create_read_tool(cwd: Path) -> ToolDefinition:
    """Make a read tool. Relative paths start at `cwd`."""

    def read(arguments: ReadArguments) -> str:
        path = resolve_to_cwd(arguments.path, cwd)
        return _read_lines(path, arguments.offset, arguments.limit)

    async def execute(arguments: ReadArguments, _: ToolUpdateCallback) -> str:
        # In a thread, so that Ctrl+C gets through while this is busy
        return await asyncio.to_thread(read, arguments)

    def view(arguments: ReadArguments) -> ToolView:
        return ToolView(name="read", subject=arguments.path, max_rows=0)

    return ToolDefinition(
        name="read",
        description=(
            f"Read a text file. One call shows at most {MAX_LINES} lines or {MAX_KB}KB. "
            "Use offset to read on."
        ),
        parameters=ReadArguments,
        execute=execute,
        prompt_guidelines=[
            "Look at files with your tools instead of guessing what is in them."
        ],
        view=view,
    )


def _read_lines(path: Path, offset: int, limit: int) -> str:
    """Return the wanted lines, and say where to go on when there are more."""
    lines: list[str] = []
    total = 0
    # Only \n ends a line, like in grep. Python would also count a lone \r.
    with path.open(encoding="utf-8", newline="\n") as file:
        # Count all lines, but keep only the wanted ones: the file may be huge
        for line in file:
            total += 1
            if offset <= total < offset + min(limit, MAX_LINES):
                lines.append(line)
    # An empty file does not have a line 1 either, but reading it is fine
    if offset > 1 and offset > total:
        raise ValueError(f"Offset {offset} is too high: the file has {total} lines")

    shown: list[str] = []
    size = 0
    for line in lines:
        size += len(line.encode())
        if size > MAX_KB * 1024:
            break
        shown.append(line)

    notes = []
    if lines and not shown:
        # The first line alone is too long. Show its beginning, or the model could
        # never get past it. "ignore" drops a character that the cut splits in two.
        beginning = lines[0].encode()[: MAX_KB * 1024]
        shown.append(beginning.decode(errors="ignore") + "\n")
        notes.append(f"Line {offset} is cut after {MAX_KB}KB.")
    last = offset - 1 + len(shown)
    if last < total:
        notes.append(
            f"Showing lines {offset}-{last} of {total}. "
            f"Use offset={last + 1} to continue."
        )

    text = "".join(shown)
    if notes:
        text += f"\n[{' '.join(notes)}]"
    return text
