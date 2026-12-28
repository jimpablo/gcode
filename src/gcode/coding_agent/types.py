"""The words the Coding Agent layer uses: tools that bring their own rules and looks."""

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel

from gcode.agent.types import AgentTool


class ViewText(BaseModel):
    """Some lines in the box of a tool."""

    text: str
    # What an edit does with these lines
    change: Literal["added", "removed"] | None = None


class ToolView(BaseModel):
    """What the box of one Tool Call shows. Only data: the screen decides how it looks.

    When the tool fails, its error takes the place of the body.
    """

    name: str
    # What the tool works on, such as a command or a path
    subject: str = ""
    # None stands for the Tool Result
    body: list[ViewText] | None = None
    # A part of the Tool Result that only an open box shows, as a regular expression
    details: str = ""
    # How many rows of the body a closed box shows, and from which end. None is for all.
    max_rows: int | None = 5
    keep: Literal["start", "end"] = "end"
    shows_time: bool = False


class ToolDefinition(AgentTool):
    """A tool that also tells the model how to use it well, and the user what it does."""

    # Rules for the model. They go into the system prompt.
    prompt_guidelines: list[str]
    # Gets the arguments of a Tool Call. A tool without it gets a box with its name.
    view: Callable[[Any], ToolView] | None = None
