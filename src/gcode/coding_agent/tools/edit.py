"""The edit tool: replaces parts of a file and leaves the rest alone."""

import re
from pathlib import Path

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.path_utils import resolve_to_cwd
from gcode.coding_agent.types import ToolDefinition


class Edit(BaseModel):
    old_text: str = Field(
        alias="oldText",
        description=(
            "Exact text to replace. It must be in the original file exactly once, "
            "and must not overlap with the oldText of another edit."
        ),
    )
    new_text: str = Field(alias="newText", description="Text to put in its place")


class EditArguments(BaseModel):
    path: str = Field(description="Path to the file to edit (relative or absolute)")
    edits: list[Edit] = Field(
        description=(
            "One or more replacements. Each oldText is looked up in the original file, "
            "not in the result of the edits before it."
        ),
    )


def create_edit_tool(cwd: Path) -> ToolDefinition:
    """Make an edit tool. Relative paths start at `cwd`."""

    async def execute(arguments: EditArguments, _: ToolUpdateCallback) -> str:
        path = resolve_to_cwd(arguments.path, cwd)
        original = path.read_bytes().decode()
        path.write_bytes(_apply_edits(original, arguments.edits).encode())
        count = len(arguments.edits)
        return f"Successfully replaced {count} block(s) in {arguments.path}"

    return ToolDefinition(
        name="edit",
        description=(
            "Replace exact pieces of text in one file. "
            "If one edit does not fit, none of them is made."
        ),
        parameters=EditArguments,
        execute=execute,
        prompt_guidelines=[
            "Use edit for small changes, with all changes to one file in one call."
        ],
    )


def _apply_edits(original: str, edits: list[Edit]) -> str:
    """Make all edits, or raise an error that says which one does not fit."""
    # The file may have \r\n where the model writes \n, so search a copy with only \n
    text = original.replace("\r\n", "\n")
    # Where each character of `text` starts in `original`. There, \r\n takes up two.
    starts = [match.start() for match in re.finditer(r"\r\n|.", original, re.DOTALL)]
    starts.append(len(original))

    # Find every place first, so that one edit cannot change what another one finds
    places: list[tuple[int, int, int]] = []
    for number, edit in enumerate(edits):
        old_text = edit.old_text.replace("\r\n", "\n")
        found = text.find(old_text)
        if found == -1:
            raise ValueError(
                f"edits[{number}]: oldText was not found. It must match the file "
                "exactly, with all spaces and line breaks."
            )
        if text.find(old_text, found + 1) != -1:
            raise ValueError(
                f"edits[{number}]: oldText is in the file more than once. "
                "Add more of the text around it."
            )
        places.append((starts[found], starts[found + len(old_text)], number))

    # Put the new file together: what stays, a new text, what stays, and so on
    pieces: list[str] = []
    position = 0
    previous = None
    for start, end, number in sorted(places):
        if start < position:
            raise ValueError(
                f"edits[{previous}] and edits[{number}] overlap. "
                "Merge them into one edit."
            )
        new_text = edits[number].new_text.replace("\r\n", "\n")
        pieces.append(original[position:start])
        pieces.append(new_text.replace("\n", _line_end(original, start)))
        position = end
        previous = number
    pieces.append(original[position:])
    return "".join(pieces)


def _line_end(text: str, position: int) -> str:
    """Return what ends the line at `position`: \\n or \\r\\n."""
    newline = text.find("\n", position)
    if newline == -1:
        # The last line may have no end of its own. Then the line before it counts.
        newline = text.rfind("\n")
    return "\r\n" if text.endswith("\r\n", 0, newline + 1) else "\n"
