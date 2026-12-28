"""The conversation on the screen: what the user, the model and gcode have said."""

from collections.abc import Sequence

from markdown_it import MarkdownIt
from textual.containers import VerticalScroll
from textual.widgets import Markdown, Static

from gcode.ai.types import AssistantMessage, Message
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.interactive.tool_box import ToolBox
from gcode.coding_agent.model_config import CUT_OFF_HINT
from gcode.coding_agent.types import ToolDefinition


def _markdown_parser() -> MarkdownIt:
    # Without this option, words such as <div> are missing on the screen
    return MarkdownIt("gfm-like", {"html": False})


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

    async def show_preview(self, text: str) -> None:
        """Draw the text of a reply that is still arriving. `text` is all of it so far."""
        text = clean_text(text)
        if self._preview is None:
            self._preview = await self._add_markdown("")
        # Drawing only the new part is much faster
        new = text.removeprefix(self._preview.source)
        if new:
            await self._preview.append(new)

    async def add_message(self, message: Message) -> None:
        """Draw a complete message. It takes the place of the preview."""
        # In a batch, so that the screen never shows both
        with self.app.batch_update():
            match message.role:
                case "user":
                    await self._add_line(f"> {message.content}", "user")
                case "assistant":
                    await self._add_reply(message)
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
        await self._add_line(f"Error: {text}", "error")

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
        # Find the first one whose title is on the screen, or a long one that fills it
        first, first_row = self.children[0], 0
        for child in self.children:
            row = child.virtual_region.y - top
            if row >= self.size.height:
                break
            first, first_row = child, row
            # The title is in the second row
            if row >= -1:
                break

        def scroll_back() -> None:
            start, height = first.virtual_region.y, first.virtual_region.height
            # When the long one is too short now for the old place, show its start
            y = start - first_row if -first_row < height else start
            self.scroll_to(y=y, animate=False, release_anchor=False)

        self.call_after_refresh(scroll_back)

    async def _add_reply(self, reply: AssistantMessage) -> None:
        for part in reply.content:
            if part.type == "text":
                await self._add_markdown(clean_text(part.text))
        self._unfinished = [
            ToolBox(call, self._tools, self._boxes_are_open)
            for call in reply.tool_calls
        ]
        await self.mount_all(self._unfinished)
        if reply.stop_reason == "aborted":
            await self._add_line("Stopped.", "note")
        elif reply.failed:
            await self.add_error(reply.error_message or "")
        elif reply.stop_reason == "length":
            await self.add_error(CUT_OFF_HINT)

    def _find_box(self, call_id: str) -> ToolBox:
        # The first one: a bad Provider may give two Tool Calls the same id
        return next(box for box in self._unfinished if box.call_id == call_id)

    async def _add_markdown(self, text: str) -> Markdown:
        markdown = Markdown(text, classes="model", parser_factory=_markdown_parser)
        await self.mount(markdown)
        return markdown

    async def _add_line(self, text: str, kind: str) -> None:
        # Without markup=False, Textual reads words such as [bold] as formatting
        await self.mount(Static(clean_text(text), markup=False, classes=kind))
