"""The colored box of one Tool Call: what the tool does, and what came out of it."""

import contextlib
from collections.abc import Sequence

from pydantic import ValidationError
from textual.content import Content
from textual.geometry import Size
from textual.timer import Timer
from textual.widget import Widget

from gcode.ai.stopwatch import Stopwatch
from gcode.ai.types import ToolCall, ToolResultMessage
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.types import ToolDefinition, ToolView, ViewText

DIM = "#aaaaaa"
# What stands before a line, and its color
SIGNS = {None: ("", DIM), "added": ("+ ", "#8fce8f"), "removed": ("- ", "#ff8787")}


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
        self._lines = _to_lines(self._view.body or [])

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
        if result.is_error:
            # The error always looks the same, and the title stays
            self._view = ToolView(name=self._view.name, subject=self._view.subject)
        if self._view.body is None:
            self._lines = _to_lines([ViewText(text=result.content)])
        self.set_class(result.is_error, "failed")
        self.set_class(not result.is_error, "worked")
        self.refresh(layout=True)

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
        body, hidden = self._lines, 0
        if not self._is_open:
            body, hidden = _cut(self._lines, width, view)
        # When nothing is shown at all, the title alone says enough
        if body and hidden:
            word = "line" if hidden == 1 else "lines"
            hint = Content.styled(f"... {hidden} more {word}, Ctrl+O", DIM)
            body = [*body, hint] if view.keep == "start" else [hint, *body]
        rows = [title, *body]
        time = ""
        if self._stopwatch:
            time = f"Running for {self._stopwatch.elapsed_ms() // 1000}s"
        elif self._took_ms is not None:
            time = f"Took {self._took_ms / 1000:.1f}s"
        if time:
            rows.append(Content.styled(time, f"italic {DIM}"))
        return Content("\n").join(rows)


def _describe(call: ToolCall, tools: Sequence[ToolDefinition]) -> ToolView:
    """Ask the tool what its box shows. When that is not possible, show only its name."""
    for tool in tools:
        if tool.name == call.name and tool.view:
            # The arguments can be wrong. The Tool Result then says so.
            with contextlib.suppress(ValidationError):
                return tool.view(tool.parameters.model_validate(call.arguments))
    return ToolView(name=call.name)


def _to_lines(body: list[ViewText]) -> list[Content]:
    lines: list[Content] = []
    for part in body:
        text = clean_text(part.text).rstrip("\n")
        sign, style = SIGNS[part.change]
        if sign or text:
            lines += [Content.styled(sign + line, style) for line in text.split("\n")]
    return lines


def _cut(lines: list[Content], width: int, view: ToolView) -> tuple[list[Content], int]:
    """Return the rows that fit in, and how many lines are not complete in them.

    A line that is wider than the box takes several rows.
    """
    if view.max_rows is None:
        return lines, 0
    # To keep the end, do everything from the end
    step = -1 if view.keep == "end" else 1
    shown: list[Content] = []
    for index, line in enumerate(lines[::step]):
        rows = line.wrap(width)[::step]
        room = view.max_rows - len(shown)
        shown += rows[:room]
        if len(rows) > room:
            return shown[::step], len(lines) - index
    return shown[::step], 0
