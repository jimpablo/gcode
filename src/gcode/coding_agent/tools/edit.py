"""The edit tool: replaces parts of a file and leaves the rest alone."""

import asyncio
import re
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import Path

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.path_utils import resolve_to_cwd
from gcode.coding_agent.types import ToolDefinition, ToolView, ViewText


class Edit(BaseModel):
    old_text: str = Field(
        alias="oldText",
        min_length=1,
        description=(
            "Exact text to replace. It must be in the original file exactly once, "
            "and must not overlap with the oldText of another edit."
        ),
    )
    new_text: str = Field(alias="newText", description="Text to put in its place")


class EditArguments(BaseModel):
    path: str = Field(description="Path to the file to edit (relative or absolute)")
    edits: list[Edit] = Field(
        min_length=1,
        description=(
            "One or more replacements. Each oldText is looked up in the original file, "
            "not in the result of the edits before it."
        ),
    )


def create_edit_tool(cwd: Path) -> ToolDefinition:
    """Make an edit tool. Relative paths start at `cwd`."""

    def edit(arguments: EditArguments) -> str:
        path = resolve_to_cwd(arguments.path, cwd)
        original = path.read_bytes().decode()
        changed = _apply_edits(original, arguments.edits)
        if changed == original:
            raise ValueError(f"No changes made to {arguments.path}")
        path.write_bytes(changed.encode())
        count = len(arguments.edits)
        return f"Successfully made {count} edit(s) in {arguments.path}"

    async def execute(arguments: EditArguments, _: ToolUpdateCallback) -> str:
        # In a thread, so that Ctrl+C gets through while this is busy
        return await asyncio.to_thread(edit, arguments)

    def view(arguments: EditArguments) -> ToolView:
        body = [text for edit in arguments.edits for text in _changed_lines(edit)]
        return ToolView(name="edit", subject=arguments.path, body=body, max_rows=None)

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
        view=view,
    )


def _changed_lines(edit: Edit) -> list[ViewText]:
    """Return the lines that are removed and added.

    Models often repeat the lines around a change. They stay as they are.
    """
    old = edit.old_text.replace("\r\n", "\n").split("\n")
    new = edit.new_text.replace("\r\n", "\n").split("\n")
    changes: list[ViewText] = []
    steps = SequenceMatcher(None, old, new).get_opcodes()
    for kind, old_start, old_end, new_start, new_end in steps:
        if kind != "equal":
            removed, added = old[old_start:old_end], new[new_start:new_end]
            changes += [ViewText(text=line, change="removed") for line in removed]
            changes += [ViewText(text=line, change="added") for line in added]
    return changes


def _apply_edits(original: str, edits: list[Edit]) -> str:
    """Make all edits, or raise an error that says which one does not fit."""
    # Models write \n, even when the file has \r\n. So search a copy with only \n.
    copy = original.replace("\r\n", "\n")

    # Find every place first, so that one edit cannot change what another one finds
    places: list[tuple[int, int, int]] = []
    for number, edit in enumerate(edits):
        old_text = edit.old_text.replace("\r\n", "\n")
        start = _find_once(copy, old_text, number)
        places.append((start, start + len(old_text), number))
    places.sort()
    for (_, end, number), (next_start, _, next_number) in pairwise(places):
        if next_start < end:
            raise ValueError(
                f"edits[{number}] and edits[{next_number}] overlap. "
                "Merge them into one edit."
            )

    # A \r\n is one character in the copy, but two in the original. This list says
    # where each character of the copy is in the original.
    positions = [match.start() for match in re.finditer(r"\r\n|.", original, re.DOTALL)]
    positions.append(len(original))

    # Go from the last place to the first, so that the earlier places do not move
    result = original
    for start, end, number in reversed(places):
        line_end = _line_end(original, positions[start])
        new_text = edits[number].new_text.replace("\r\n", "\n")
        new_text = new_text.replace("\n", line_end)
        result = result[: positions[start]] + new_text + result[positions[end] :]
    return result


def _find_once(text: str, old_text: str, number: int) -> int:
    """Return where `old_text` starts. It must be in `text` exactly once."""
    start = text.find(old_text)
    if start == -1:
        raise ValueError(
            f"edits[{number}]: oldText was not found. It must match the file "
            "exactly, with all spaces and line breaks."
        )
    if text.find(old_text, start + 1) != -1:
        raise ValueError(
            f"edits[{number}]: oldText is in the file more than once. "
            "Add more of the text around it."
        )
    return start


def _line_end(text: str, position: int) -> str:
    """Return what ends the line at `position`: \\n or \\r\\n."""
    newline = text.find("\n", position)
    if newline == -1:
        # The last line may have no end of its own. Then the line before it counts.
        newline = text.rfind("\n")
    return "\r\n" if text.endswith("\r\n", 0, newline + 1) else "\n"
