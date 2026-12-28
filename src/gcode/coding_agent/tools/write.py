"""The write tool: puts a whole file on disk."""

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.path_utils import resolve_to_cwd
from gcode.coding_agent.types import ToolDefinition, ToolView, ViewText


class WriteArguments(BaseModel):
    path: str = Field(description="Path to the file to write (relative or absolute)")
    content: str = Field(description="Content to write to the file")


def create_write_tool(cwd: Path) -> ToolDefinition:
    """Make a write tool. Relative paths start at `cwd`."""

    def write(arguments: WriteArguments) -> str:
        path = resolve_to_cwd(arguments.path, cwd)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(arguments.content.encode())
        return f"Successfully wrote to {arguments.path}"

    async def execute(arguments: WriteArguments, _: ToolUpdateCallback) -> str:
        # In a thread, so that Ctrl+C gets through while this is busy
        return await asyncio.to_thread(write, arguments)

    def view(arguments: WriteArguments) -> ToolView:
        return ToolView(
            name="write",
            subject=arguments.path,
            body=[ViewText(text=arguments.content)],
            max_rows=10,
            keep="start",
        )

    return ToolDefinition(
        name="write",
        description=(
            "Write a whole file. Replaces the file if it exists, "
            "and makes missing parent folders."
        ),
        parameters=WriteArguments,
        execute=execute,
        prompt_guidelines=["Use write only for new files or complete rewrites."],
        view=view,
    )
