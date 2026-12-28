"""The colored box of one Tool Call: what the tool does, and what came out of it."""

import contextlib
import re
from collections.abc import Sequence

from pydantic import ValidationError
from textual.content import Content
from textual.geometry import Size
from textual.timer import Timer
from textual.widget import Widget

from gcode.ai.stopwatch import Stopwatch
from gcode.ai.types import ToolCall, ToolResultMessage
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.types import ToolDefinition, ToolView

DIM = "#aaaaaa"
RED = "#ff8787"
GREEN = "#8fce8f"
# The color of a line, and what stands before it
LOOKS = {None: (DIM, ""), "added": (GREEN, "+ "), "removed": (RED, "- ")}


class ToolBox(Widget):
    def __init__(
        self, call: ToolCall, tools: Sequence[ToolDefinition], is_open: bool
    ) -> None:
        super().__init__(classes="tool")
        self.call_id = call.id
        self._is_open = is_open
        self._view = _describe(call, tools)
        self._stopwatch: Stopwatch | None = None
        self._timer: Timer | None = None
        self._took_ms: int | None = None
        # All that an open box shows below the title
        self._lines: list[Content] = []
        for part in self._view.body or []:
            self._lines += _split(part.text, *LOOKS[part.change])
        # The ones of them that a closed box may show
        self._main_lines = self._lines

    def start(self) -> None:
        """The tool runs now. Show for how long, if it wants that."""
        if self._view.shows_time:
            self._stopwatch = Stopwatch()
            self._timer = self.set_interval(1, self.refresh)
            self.refresh(layout=True)

    def finish(self, result: ToolResultMessage) -> None:
        """Show what came out of the tool."""
        if self._timer:
            self._timer.stop()
        self._stopwatch = None
        if self._view.shows_time:
            self._took_ms = result.duration_ms
        view = self._view
        if result.is_error:
            # The error takes the place of the body, and looks the same for every tool
            self._view = view = ToolView(
                name=view.name, subject=view.subject, details=view.details
            )
        if view.body is None:
            color = RED if result.is_error else DIM
            self._lines = _split(result.content, color)
            main_text = re.sub(view.details, "", result.content)
            self._main_lines = _split(main_text, color)
        self.set_class(result.is_error, "failed")
        self.set_class(not result.is_error, "worked")
        self.refresh(layout=True)

    def interrupt(self) -> None:
        """Say that no Tool Result will come, for example because gcode was killed."""
        self.finish(
            ToolResultMessage(
                tool_call_id=self.call_id,
                tool_name=self._view.name,
                content="Interrupted. It may have partly run.",
                is_error=True,
            )
        )

    def set_open(self, is_open: bool) -> None:
        """Show all of the text, or only a part."""
        self._is_open = is_open
        self.refresh(layout=True)

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return self._draw(width).get_height({}, width)

    def render(self) -> Content:
        return self._draw(self.content_size.width)

    def _draw(self, width: int) -> Content:
        view = self._view
        title = Content.assemble(
            (clean_text(view.name), "bold"),
            " ",
            (clean_text(view.subject), "bold ansi_cyan"),
        )
        body, complete = self._lines, len(self._lines)
        if not self._is_open and view.max_rows is not None:
            from_end = view.keep == "end"
            body, complete = _cut(self._main_lines, width, view.max_rows, from_end)
        hidden = len(self._lines) - complete
        # When nothing is shown at all, the title alone says enough
        if body and hidden:
            word = "line" if hidden == 1 else "lines"
            hint = Content.styled(f"... {hidden} more {word}, Ctrl+O", DIM)
            body = [*body, hint] if view.keep == "start" else [hint, *body]
        rows = [title, *body]
        if time := self._describe_time():
            rows.append(Content.styled(time, f"italic {DIM}"))
        return Content("\n").join(rows)

    def _describe_time(self) -> str:
        if self._stopwatch:
            return f"Running for {self._stopwatch.elapsed_ms() // 1000}s"
        if self._took_ms is not None:
            return f"Took {self._took_ms / 1000:.1f}s"
        return ""


def _describe(call: ToolCall, tools: Sequence[ToolDefinition]) -> ToolView:
    """Ask the tool what its box shows. When that is not possible, show only its name."""
    for tool in tools:
        if tool.name == call.name and tool.view:
            # The arguments can be wrong. The Tool Result then says so.
            with contextlib.suppress(ValidationError):
                return tool.view(tool.parameters.model_validate(call.arguments))
    return ToolView(name=call.name)


def _split(text: str, color: str, sign: str = "") -> list[Content]:
    """Turn text from outside into lines that are safe to draw."""
    text = clean_text(text).rstrip("\n")
    if not text and not sign:
        return []
    return [Content.styled(sign + line, color) for line in text.split("\n")]


def _cut(
    lines: list[Content], width: int, max_rows: int, from_end: bool
) -> tuple[list[Content], int]:
    """Return the lines that fit in, and how many of them are complete.

    A line that is wider than the box takes several rows. So one line may be cut.
    """
    # To keep the end, do everything from the end
    step = -1 if from_end else 1
    shown: list[Content] = []
    room = max_rows
    for line in lines[::step]:
        rows = line.wrap(width)
        if len(rows) > room:
            return [*shown, *rows[::step][:room]][::step], len(shown)
        shown.append(line)
        room -= len(rows)
    return shown[::step], len(shown)
