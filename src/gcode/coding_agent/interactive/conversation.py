"""The conversation on the screen: what the user, the model and gcode have said."""

from collections.abc import Iterable, Sequence

from markdown_it import MarkdownIt
from textual.containers import VerticalScroll
from textual.widget import Widget
from textual.widgets import Markdown, Static

from gcode.ai.types import AssistantMessage, Message
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.interactive.tool_box import ToolBox
from gcode.coding_agent.model_config import CUT_OFF_HINT
from gcode.coding_agent.skills import shorten_skill_message
from gcode.coding_agent.types import ToolDefinition


def _markdown_parser() -> MarkdownIt:
    # Without this option, words such as <div> are missing on the screen
    return MarkdownIt("gfm-like", {"html": False})


def _markdown(text: str) -> Markdown:
    return Markdown(text, classes="model", parser_factory=_markdown_parser)


def _line(text: str, kind: str) -> Static:
    # Without markup=False, Textual reads words such as [bold] as formatting
    return Static(clean_text(text), markup=False, classes=kind)


def _error(text: str) -> Static:
    return _line(f"Error: {text}", "error")


class Conversation(VerticalScroll, can_focus=False):
    def __init__(self, tools: Sequence[ToolDefinition]) -> None:
        super().__init__()
        self._tools = tools
        self._boxes_are_open = False
        # The boxes of Tool Calls that have no Tool Result yet
        self._unfinished: list[ToolBox] = []
        # The text that is still arriving. It is only a preview.
        self._preview: Markdown | None = None

    def on_mount(self) -> None:
        # Stay at the end, unless the user scrolls up
        self.anchor()

    async def show(
        self, messages: Iterable[Message], warnings: Sequence[str] = ()
    ) -> None:
        """Draw a whole conversation in place of the one that is on the screen.

        `messages` may end early: each one is taken only right before it is drawn."""
        self._unfinished = []
        self._preview = None
        await self.remove_children()
        # The user may have scrolled up in the one before
        self.anchor()
        for message in messages:
            await self.add_message(message)
        # gcode may have been killed while a tool was running
        self._mark_interrupted_tools()
        for warning in warnings:
            await self.mount(_line(f"Warning: {warning}", "warning"))

    async def show_preview(self, text: str) -> None:
        """Draw the text of a reply that is still arriving. `text` is all of it so far."""
        text = clean_text(text)
        if self._preview is None:
            self._preview = _markdown("")
            await self.mount(self._preview)
        # Drawing only the new part is much faster
        new = text.removeprefix(self._preview.source)
        if new:
            await self._preview.append(new)

    async def add_message(self, message: Message) -> None:
        """Draw a complete message. It takes the place of the preview."""
        # In a batch, so that the screen never shows both
        with self.app.batch_update():
            if message.role != "toolResult":
                self._mark_interrupted_tools()
            match message.role:
                case "user":
                    shown = shorten_skill_message(message.content)
                    await self.mount(_line(f"> {shown}", "user"))
                case "assistant":
                    widgets = self._make_widgets(message)
                    self._unfinished = [w for w in widgets if isinstance(w, ToolBox)]
                    # Not at the end: an error may have come in below the preview
                    await self.mount_all(widgets, before=self._preview)
                case "toolResult":
                    box = self._find_box(message.tool_call_id)
                    self._unfinished.remove(box)
                    box.finish(message)
            # Only now, or a user who has scrolled up would lose the place
            if self._preview:
                await self._preview.remove()
                self._preview = None

    def start_tool(self, call_id: str) -> None:
        self._find_box(call_id).start()

    async def add_error(self, text: str) -> None:
        await self.mount(_error(text))

    def open_or_close_boxes(self) -> None:
        self._keep_place()
        self._boxes_are_open = not self._boxes_are_open
        for box in self.query(ToolBox):
            box.set_open(self._boxes_are_open)

    def _keep_place(self) -> None:
        """Before the boxes above change their size: stay with what the user reads."""
        if self.max_scroll_y == 0 or self.is_vertical_scroll_end:
            # The user is at the end, and the anchor keeps it that way
            return
        top = self.scroll_offset.y
        first = next(c for c in self.children if c.virtual_region.bottom > top)
        self.call_after_refresh(
            lambda: self.scroll_to(
                y=first.virtual_region.y, animate=False, release_anchor=False
            )
        )

    def _mark_interrupted_tools(self) -> None:
        """Do it for all that have no Tool Result yet. None will come anymore."""
        for box in self._unfinished:
            box.mark_interrupted()
        self._unfinished = []

    def _make_widgets(self, reply: AssistantMessage) -> list[Widget]:
        widgets: list[Widget] = [
            _markdown(clean_text(part.text))
            for part in reply.content
            if part.type == "text"
        ]
        widgets += [
            ToolBox(call, self._tools, self._boxes_are_open)
            for call in reply.tool_calls
        ]
        if reply.stop_reason == "aborted":
            widgets.append(_line("Stopped.", "note"))
        elif reply.failed:
            widgets.append(_error(reply.error_message or ""))
        elif reply.stop_reason == "length":
            widgets.append(_error(CUT_OFF_HINT))
        return widgets

    def _find_box(self, call_id: str) -> ToolBox:
        # The first one: a bad Provider may give two Tool Calls the same id
        return next(box for box in self._unfinished if box.call_id == call_id)
