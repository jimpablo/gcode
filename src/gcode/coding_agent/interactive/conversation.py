"""The conversation on the screen: what the user, the model and gcode have said."""

from markdown_it import MarkdownIt
from textual.containers import VerticalScroll
from textual.widgets import Markdown, Static

from gcode.ai.types import AssistantMessage, Message
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.model_config import CUT_OFF_HINT


def _markdown_parser() -> MarkdownIt:
    # Without this option, words such as <div> are missing on the screen
    return MarkdownIt("gfm-like", {"html": False})


class Conversation(VerticalScroll, can_focus=False):
    def __init__(self) -> None:
        super().__init__()
        # The text that is still arriving
        self._growing: Markdown | None = None

    def on_mount(self) -> None:
        # Stay at the end, unless the user scrolls up
        self.anchor()

    async def draw_text(self, text: str) -> None:
        """Draw a text of the model. While it grows, call this with all of it so far."""
        text = clean_text(text)
        if self._growing is None:
            self._growing = Markdown(classes="model", parser_factory=_markdown_parser)
            await self.mount(self._growing)
        shown = self._growing.source
        if text.startswith(shown):
            await self._growing.append(text[len(shown) :])
        else:
            await self._growing.update(text)

    async def add_message(self, message: Message) -> None:
        """Draw a complete message."""
        match message.role:
            case "user":
                await self._add_line(f"> {message.content}", "user")
            case "assistant":
                await self._add_reply(message)

    async def add_error(self, text: str) -> None:
        await self._add_line(f"Error: {text}", "error")

    async def _add_line(self, text: str, kind: str) -> None:
        # Without markup=False, Textual reads words such as [bold] as formatting
        await self.mount(Static(clean_text(text), markup=False, classes=kind))

    async def _add_reply(self, reply: AssistantMessage) -> None:
        for part in reply.content:
            if part.type == "text":
                # The first one may be there already, as far as it had arrived
                await self.draw_text(part.text)
                self._growing = None
        for call in reply.tool_calls:
            await self._add_line(call.name, "tool")
        if reply.stop_reason == "aborted":
            await self._add_line("Stopped.", "note")
        elif reply.failed:
            await self.add_error(reply.error_message or "")
        elif reply.stop_reason == "length":
            await self.add_error(CUT_OFF_HINT)
